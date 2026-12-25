'use strict';
const $ = id => document.getElementById(id);
const page = location.pathname.slice(1) || 'home';
$(page).hidden = false;
document.querySelector('nav a[href="'+location.pathname+'"]').classList.add('current');
document.title = page[0].toUpperCase()+page.slice(1)+' · OrbitGateway';
for(let i=0; i<170; i++){
  const dot=document.createElementNS('http://www.w3.org/2000/svg','circle');
  dot.setAttribute('cx',Math.random()*550);
  dot.setAttribute('cy',Math.random()*470);
  dot.setAttribute('r',.25+Math.random()*.95);
  dot.setAttribute('fill','#d8c3ff');
  dot.setAttribute('opacity',Math.random()*.7);
  $('stars').append(dot);
}
const messages={
  config:'Google setup is incomplete. The operator needs to configure the server environment.',
  denied:'Google access was cancelled.', state:'Sign-in expired. Start again from this browser.',
  access:'This Google account is outside the beta allowlist.',
  oauth:'Sign-in failed. Check the Google client and redirect URI.',
  gmail:'Google responded, but Gmail access failed. Check that the Gmail API is enabled.',
  permission:'Signed in. Grant Gmail read access and offline access to enable syncing.'
};
function notice(msg){
  $('notice').hidden=!msg;
  $('notice').textContent=msg;
}
const error=new URLSearchParams(location.search).get('error');
if(error){notice(messages[error]||'Sign-in failed'); history.replaceState(null,'',location.pathname)}
const api='/api/v1/';
async function request(path,method='GET',body){
  const r=await fetch(path,{method,headers:body?{'Content-Type':'application/json'}:{},
    body:body?JSON.stringify(body):undefined});
  if(r.status===401 && method==='GET' && path===api+'gmail/status')return null;
  if(!r.ok){
    const data=await r.json().catch(()=>({}));
    throw Error(typeof data.detail==='string'?data.detail:r.status===422?'Check your UPI ID format.':'Request failed ('+r.status+')');
  }
  return r.json();
}
let me, health, rows=[], busy=false, checked=false, loaded=false;
const stamp=ms=>ms?new Date(ms).toLocaleTimeString('en-IN'):'—';
function lamp(id,label,state=''){
  $(id).textContent=label;
  $(id).className=state;
}
function display(){
  const connected=!!me?.connected;
  const fresh=connected && me.last_sync && Date.now()-me.last_sync < Math.max(15000,me.poll_seconds*3000);
  lamp('server','Online','good');
  lamp('oauth',me?'Signed in':health.oauth_configured?'Ready to connect':'Setup needed',me?'good':'');
  lamp('permission',connected?(me.error?'Check access':'Granted'):'Not connected',connected?(me.error?'warn':'good'):'');
  lamp('worker',me?.error?'Retrying':fresh?'Syncing':connected?'Waiting':'Idle',me?.error?'warn':fresh?'good':'');
  $('diagnostic').textContent=me?.error ? me.error+' · Retry after '+stamp(me.retry_at) :
    me?.last_event?'Latest mail event · '+me.last_event.replaceAll('_',' '):'';
  $('diagnostic').hidden=!$('diagnostic').textContent;
  $('logout').hidden=!me;
  if(page==='home'){
    if(me){
      const a=document.querySelector('.login');
      a.href='/dashboard';a.textContent='Open dashboard →';
      $('explore').href='/transactions';$('explore').textContent='Transactions';
    }
    return;
  }
  if(page==='dashboard'){
    $('rate').textContent=health.poll_seconds+' s';
    $('linked').textContent=connected?'Connected':me?'Signed in':'Offline';
    $('email').textContent=me?.email || 'Connect Gmail to start monitoring incoming credits.';
    $('dashboard').querySelector('.login').hidden=connected&&!me?.error;
    $('test').hidden=$('disconnect').hidden=!connected;
    $('tail').textContent=me?.api_tail?'•••• '+me.api_tail:'No key';
    $('key').textContent=me?.api_tail?'Rotate key':'Create key';
    $('revoke').hidden=!me?.api_tail;
    $('key').disabled=!me;
    for(const el of $('settings').elements)el.disabled=!me;
    if(!loaded && me){
      $('settings').elements.upi.value=me.upi;
      $('settings').elements.provider.value=me.provider;
      loaded=true;
    }
    $('last').textContent=stamp(me?.last_sync);
    $('speed').textContent=me?.latency_ms!=null?me.latency_ms+' ms':'—';
    $('count').textContent=me?.messages??'—';
    if(!connected)$('read').textContent='Read-only access · No email sending';
  }
}
function render(){
  const q=$('search').value.trim().toLowerCase(),filter=$('filter').value;
  $('list').replaceChildren();
  const filtered=rows.filter(r=>(!filter||filter===r.result)&&
    [r.tx,r.note,r.payer].join(' ').toLowerCase().includes(q));
  $('empty').hidden=filtered.length>0;
  $('empty').querySelector('h3').textContent=rows.length?'No matching credits':'No credits yet';
  $('hint').textContent=rows.length?'Try another search or filter.':me?.connected?'Waiting for supported credit emails.':'Connect your inbox from the dashboard.';
  for(const r of filtered){
    const item=document.createElement('div');item.className='entry';
    const cell=(title,sub)=>{
      const d=document.createElement('div'),s=document.createElement('small');
      d.textContent=title;s.textContent=sub;d.append(s);item.append(d);
    };
    cell('₹'+(r.paise/100).toFixed(2),r.provider);
    cell(r.tx,r.note||'No payment note');
    cell(r.payer||'Unknown sender',new Date(r.received).toLocaleString('en-IN'));
    const b=document.createElement('span');b.className='badge';
    b.textContent={MATCHED:'Matched',MANUAL_REVIEW:'Review',AMOUNT_MISMATCH:'Amount mismatch'}[r.result]||'Review';
    item.append(b);$('list').append(item);
  }
}
async function sync(){
  if(busy)return;
  busy=true;
  try{
    if(!health || !checked)health=await request('/health');
    const previous=me;
    me=await request(api+'gmail/status');
    if(previous && !me){location.replace('/');return}
    display();
    if(page==='transactions'){
      const data=me?await request(api+'transactions'):[];
      if(!checked||JSON.stringify(rows)!==JSON.stringify(data)){rows=data;render()}
    }
    checked=true;
  }catch(e){
    checked=false;
    lamp('server','Unavailable','warn');lamp('worker','Unknown','warn');
    $('diagnostic').textContent='Unable to refresh. Displayed data may be stale.';$('diagnostic').hidden=false;
  }finally{busy=false}
}
function action(id,fn){
  $(id).addEventListener('click',async()=>{
    $(id).disabled=true;
    try{await fn();await sync()}catch(e){notice(e.message)}
    finally{$(id).disabled=false}
  });
}
$('settings').onsubmit=async e=>{
  e.preventDefault();
  const body=Object.fromEntries(new FormData(e.target));
  try{await request(api+'config','PUT',body);notice('UPI settings saved.');await sync()}catch(err){notice(err.message)}
};
action('test',async()=>{
  $('read').textContent='Testing Gmail…';
  try{
    const data=await request(api+'gmail/test','POST');
    $('read').textContent='Gmail read succeeded at '+stamp(data.checked);
  }catch(e){$('read').textContent='Read failed';throw e}
});
function hideKey(){$('value').value='';$('secret').hidden=true}
action('disconnect',async()=>{
  if(!confirm('Stop Gmail sync, revoke the API key and cancel pending orders?'))return;
  const r=await request(api+'gmail/disconnect','POST');hideKey();
  notice(r.google_revoked?'Gmail disconnected.':'Disconnected locally. Check access in your Google account.');
});
action('key',async()=>{
  if(me.api_tail&&!confirm('Replace the existing API key?'))return;
  const r=await request(api+'key','POST');
  $('value').value=r.key;$('secret').hidden=false;
});
action('copy',async()=>{await navigator.clipboard.writeText($('value').value);hideKey();notice('Key copied.')});
action('revoke',async()=>{
  if(!confirm('Revoke this key immediately?'))return;
  await request(api+'key','DELETE');hideKey();notice('API key revoked.');
});
$('search').oninput=$('filter').onchange=render;
$('refresh').onclick=sync;
addEventListener('pageshow',e=>{if(e.persisted)location.reload()});
sync();
if(page!=='home')setInterval(()=>{if(!document.hidden)sync()},2000);
