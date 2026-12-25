const vm = require('node:vm'),fs=require('node:fs'),assert=require('node:assert');
const app=fs.readFileSync('web/app.js','utf8'),html=fs.readFileSync('web/index.html','utf8');
function mk(){
  return {value:'',children:[],classList:{add(){}},querySelector(){return mk()},setAttribute(n,v){this[n]=v},removeAttribute(n){delete this[n]},append(x){this.children.push(x)},replaceChildren(){this.children=[]},addEventListener(k,fn){this[k]=fn},scrollIntoView(){}};
}
(async()=>{
for(const pathname of ['/','/dashboard','/transactions'])for(const connected of [true,false]){
  const ids=Object.fromEntries([...html.matchAll(/ id="(.*?)"/g)].map(m=>[m[1],mk()]));
  const els=ids.settings.elements=[mk(),mk(),mk()];els.upi=els[0];els.provider=els[1];
  const tabs=['payments','inbox','play','prefs'].map(panel=>({...mk(),dataset:{panel}}));
  const document={getElementById(id){assert(ids[id],id);return ids[id]},querySelectorAll(){return tabs},querySelector:()=>mk(),createElement:mk,createElementNS:mk};
  let match=null,created=false, cancelled=false, reason=null, detected=false, manual=false;
  const data=()=>({status:match==='AMOUNT_MATCHED'?match:manual?'PAID':cancelled?'CANCELLED':'PENDING',review:reason?{state:'AMBIGUOUS',reason}:detected?{state:match||'CREDIT_DETECTED',tx:'TXABC12345',provider:'FamApp',received:Date.now()}:null,match_method:manual?'MERCHANT_CONFIRMED':null,id:'ORBITPAY-a12345678901',amount:'1.25',upi:'merchant@upi',qr_url:'/demo.png'});
  const fetch=async (path,options={})=>{
    const status=path.includes('gmail/status')&&!connected?401:200;
    let payload;
    if(path==='/health')payload={oauth_configured:true,poll_seconds:1,ok:true};
    else if(path.endsWith('gmail/status'))payload={connected,email:'test@example.org',upi:'merchant@upi',provider:'Auto',poll_seconds:1,last_sync:Date.now(),checks:11,messages:2};
    else if(path.includes('transactions'))payload=[{paise:1500,received:Date.now(),result:'MATCHED'}];
    else if(path.endsWith('payments')&&options.method==='POST'){
      assert(options.headers['Idempotency-Key']);assert.equal(JSON.parse(options.body).amount,'1.25');
      created=true;payload=data();
    }else if(path.endsWith('payments'))payload=created?[data()]:[];
    else if(path.endsWith('undo-amount-match')){match=null;payload=data()}
    else if(path.endsWith('confirm-receipt')){
      assert.equal(JSON.parse(options.body).bank_checked,true);manual=true;detected=false;payload=data();
    }
    else if(path.endsWith('cancel')){cancelled=true;payload=data()}
    else if(path.endsWith('/verify'))payload={order:data(),evidence:'MANUAL_REVIEW'};
    else if(path.endsWith('/scan'))payload={checked:1,results:{MATCHED:1}};
    else throw Error(path);
    return {status,ok:status===200,json:async()=>payload};
  };
  vm.runInNewContext(app,{document,fetch,location:{pathname,search:''},URLSearchParams,setInterval(){},addEventListener(){},crypto:require('crypto'),window:{innerWidth:380},confirm:()=>true,performance});
  const tick=()=>new Promise(r=>setImmediate(r));await tick();
  assert.equal(ids.server.textContent,'Online');
  assert.equal(ids.worker.textContent,connected?'Syncing':'Idle');
  if(pathname==='/dashboard'){
    assert.equal(ids.key.disabled,!connected);
    assert.equal(ids.make.disabled,!connected);
    assert.equal(ids.payments.hidden,!connected);
    if(connected){
      ids.amount.value='1.25';await ids.generate.onsubmit({preventDefault(){}});
      assert.equal(ids.state.textContent,'PENDING');
      assert.equal(ids.qr.src,'/demo.png');
      assert.equal(ids.orders.children.length,1);
      ids.tx.value='TXABC12345';await ids.evidence.onsubmit({preventDefault(){}});
      assert.match(ids.verdict.textContent,/MANUAL REVIEW/);
      await ids.cancel.click();assert.equal(ids.state.textContent,'CANCELLED');assert(ids.qr.hidden);
      cancelled=false;
      for(const [why,copy] of [['MULTIPLE_CREDITS',/unassigned credits/],['MULTIPLE_OPEN_ORDERS',/open orders/]]){
        reason=why;tabs[0].onclick();await tick();
        assert.equal(ids.state.textContent,'REVIEW');assert(ids.qr.hidden);assert(ids.bankConfirm.hidden);
        assert.match(ids.reviewDetails.textContent,copy);
      }
      reason=null;detected=true;match='CHECKING_AMOUNT';tabs[0].onclick();await tick();
      assert.equal(ids.state.textContent,'CHECKING');assert(ids.bankConfirm.hidden);assert(ids.qr.hidden);
      match='AMOUNT_MATCHED';tabs[0].onclick();await tick();
      assert.equal(ids.state.textContent,'AMOUNT MATCHED');assert(!ids.undoMatch.hidden);assert(ids.qr.hidden);
      await ids.undoMatch.click();await tick();assert(ids.undoMatch.hidden);
      assert.equal(ids.orders.children[0].children[1].textContent,'CREDIT DETECTED');
      assert.equal(ids.state.textContent,'CREDIT DETECTED');assert(ids.qr.hidden);assert(!ids.bankConfirm.hidden);
      await ids.bankConfirm.click();assert.equal(ids.state.textContent,'PAID · MANUAL');assert(ids.bankConfirm.hidden);
      tabs[1].onclick();await tick();await ids.scan.click();
      assert.match(ids.scanResult.textContent,/1 matched/);assert.equal(ids.credits.children.length,1);
      tabs[2].onclick();await tick();ids.route.value='/health';await ids.run.click();
      assert.match(ids.httpStatus.textContent,/HTTP 200/);
    }
  }
  if(pathname==='/transactions')assert.equal(ids.list.children.length,connected?1:0);
  console.log('OK',pathname,connected);
}
})()
