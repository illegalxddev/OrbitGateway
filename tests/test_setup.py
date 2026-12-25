import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from contextlib import redirect_stdout
from deploy.configure import configure, URL


class ConfigTest(TestCase):
    def test_new_config(self):
        source = Path(".env.example").read_text().replace("ENCRYPTION_KEY=", "ENCRYPTION_KEY=test-key")
        with TemporaryDirectory() as d:
            env = Path(d)/"orbit.env"
            env.write_text(source)
            answers = ["123.apps.googleusercontent.com","Demo@example.org, Test@example.org"]
            with patch("builtins.input",side_effect=answers), patch("getpass.getpass",return_value="test-secret"), redirect_stdout(io.StringIO()) as out:
                configure(env)
            self.assertNotIn("test-secret",out.getvalue())
            self.assertIn("ALLOWED_EMAILS=demo@example.org,test@example.org",env.read_text())
            self.assertIn("GOOGLE_CLIENT_SECRET=test-secret",env.read_text())
            self.assertIn("ENCRYPTION_KEY=test-key",env.read_text())
            self.assertEqual(os.stat(env).st_mode & 0o777,0o600)
            self.assertEqual(next(Path(d).glob("orbit.env.bak.*")).read_text(),source)

    def test_existing_config(self):
        with TemporaryDirectory() as d:
            env = Path(d)/"orbit.env"
            env.write_text("ENCRYPTION_KEY=kept\nDB_PATH=/var/lib/old.db\nBASE_URL=https://old.example\n"
                           "GOOGLE_REDIRECT_URI=https://old.example/path\nGOOGLE_CLIENT_SECRET=old-secret\n"
                           "GOOGLE_CLIENT_ID=old.apps.googleusercontent.com\nALLOWED_EMAILS=a@example.org\n")
            with patch("builtins.input",return_value=""),patch("getpass.getpass",return_value=""),redirect_stdout(io.StringIO()):
                configure(env)
            text=env.read_text()
            self.assertIn("BASE_URL="+URL,text)
            self.assertIn("GOOGLE_REDIRECT_URI="+URL+"/auth/google/callback",text)
            self.assertIn("GOOGLE_CLIENT_SECRET=old-secret",text)
            self.assertIn("ENCRYPTION_KEY=kept",text)
            self.assertIn("DB_PATH=/var/lib/old.db",text)
            self.assertNotIn("old.example",text)

    def test_domain_consistency(self):
        env=Path(".env.example").read_text()
        caddy=Path("deploy/Caddyfile").read_text()
        host=URL.split("//")[1]
        self.assertIn("BASE_URL="+URL,env)
        self.assertIn("GOOGLE_REDIRECT_URI="+URL+"/auth/google/callback",env)
        self.assertIn(host+" {",caddy)
        self.assertIn("api."+host+" {",caddy)
        self.assertIn("redir "+URL+"/",caddy)
