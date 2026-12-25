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
async function request(path,method='GET',body,headers={}){
  const r=await fetch(path,{method,headers:body?{'Content-Type':'application/json',...headers}:headers,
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
      $('exactMode').value=me.exact_amount?'on':'off';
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
    b.textContent={MATCHED:'Reference matched',AMOUNT_MATCHED:'Amount matched',MERCHANT_CONFIRMED:'Merchant confirmed',MANUAL_REVIEW:'Review',AMOUNT_MISMATCH:'Amount mismatch'}[r.result]||'Review';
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
    if(previous && previous.email!==me?.email){location.replace('/');return}
    display();
    if(page==='dashboard')await updateWorkspace();
    if(page==='transactions'){
      const data=me?await request(api+'transactions'):[];
      if(!checked||JSON.stringify(rows)!==JSON.stringify(data)){rows=data;render()}
    }
    checked=true;
  }catch(e){
    checked=false;
    if(page==='dashboard'){$('running').textContent='Offline';$('running').className='';$('make').disabled=true;}
    lamp('server','Unavailable','warn');lamp('worker','Unknown','warn');
    $('diagnostic').textContent='Unable to refresh. Displayed data may be stale.';$('diagnostic').hidden=false;
  }finally{busy=false}
}
function action(id,fn){
  $(id).addEventListener('click',async()=>{
    $(id).disabled=true;
    try{await fn();await sync()}catch(e){notice(e.message)}
    finally{$(id).disabled=false;if(id==='scan')monitor()}
  });
}
$('settings').onsubmit=async e=>{
  e.preventDefault();
  const body=Object.fromEntries(new FormData(e.target));
  body.exact_amount=$('exactMode').value==='on';
  if(body.exact_amount&&body.provider!=='FamApp')return notice('Select FamApp as provider for exact amount matching.');
  if(me&&(me.upi!==body.upi||me.provider!==body.provider)&&me.upi&&
      !confirm('Changing UPI ID or provider will cancel pending orders. Continue?'))return;
  try{await request(api+'config','PUT',body);notice('UPI settings saved.');pendingId=null;switchPanel('payments');await sync()}catch(err){notice(err.message)}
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
const reasons={
  OUTGOING:'Outgoing payment. No incoming credit recorded.',
  AMOUNT_MATCHED:'Linked by exact amount and time. Check your bank before delivery.',
  CHECKING_AMOUNT:'Checking for competing credits. Do not pay again.',
  MERCHANT_CONFIRMED:'Receipt manually confirmed by the merchant. No automatic reference match.',
  MATCHED:'Exact reference and amount matched a credit email. Confirm settlement in your bank.',
  MANUAL_REVIEW:'Credit found without an eligible matching note. Check the bank before fulfilling.',
  NO_MATCH:'No credit with this transaction ID in your synced alerts yet.',
  AMOUNT_MISMATCH:'The credited amount differs from the order.',
  DIFFERENT_ORDER:'This reference belongs to another order.',
  OUT_OF_WINDOW:'The alert falls outside the allowed time window.',
  AUTH_REJECTED:'Sender authentication was missing, ambiguous or did not pass.',
  EXCLUDED_FOLDER:'Mail excluded by its spam, trash, draft or sent label.',
  FILTERED:'Provider excluded by the receiving account settings.',
  UNRECOGNIZED:'Unsupported format, non-credit message or missing transaction details.',
  DUPLICATE:'Already recorded. No second credit was added.',
  SCAN_EMPTY:'No recent messages from the supported senders.',
  SCAN_ERROR:'Manual scan interrupted. Check Gmail access.',
  SYNC_ERROR:'Sync failed. The worker will retry.',
  RECOVERING_24H:'Gmail history expired. Checking recent provider messages.',
  OVERSIZED:'Skipped an oversized message.',REMOVED:'Message no longer available.'
};
let selected=null, revision=0, creating=false, scanning=false, cooldown=0, pendingId=null;
let lastOrders='',lastLog='',lastCredits='',panelName='';
function switchPanel(name){
  for(const tab of document.querySelectorAll('[data-panel]')){
    const active=tab.dataset.panel===name;
    $(tab.dataset.panel).hidden=!active;
    tab.setAttribute('aria-pressed',String(active));
  }
  panelName=name;
}
function add(parent,tag,text){
  const el=document.createElement(tag);el.textContent=text;parent.append(el);return el;
}
const dateTime=value=>value?new Date(value).toLocaleString('en-IN'):'—';
function describe(item){
  const code=item.code;
  return reasons[code]||code.replaceAll('_',' ');
}
function monitor(){
  const logged=!!me, enabled=!!me?.connected, ready=enabled&&!!me.upi;
  if(!panelName)switchPanel(ready?'payments':'prefs');
  $('accountLine').textContent=logged?me.email+' · '+(me.upi||'Save a receiving address'):'Connect Google in Settings to start.';
  $('destination').textContent=ready?'Pay to  ·  '+me.upi+'  /  '+me.provider:
    enabled?'Save your UPI ID in Settings first.':'Connect your Gmail account in Settings first.';
  $('configure').hidden=ready;
  $('orderHint').textContent=me?.exact_amount?'Exact amount on · 5 minutes · One open order per amount.':'Exact amount matching is available for FamApp in Settings.';
  $('make').disabled=!ready||creating;
  $('checks').textContent=me?.checks??'—';
  $('processed').textContent=me?.messages??'—';
  $('pulse').textContent=stamp(me?.last_sync);
  $('running').textContent=$('worker').textContent;
  $('running').className=$('worker').className==='good'?'bright':'';
  $('duration').textContent=$('speed').textContent;
  $('interval').textContent=$('rate').textContent;
  $('mailtime').textContent=dateTime(me?.last_mail?.received);
  $('mailsource').textContent=me?.last_mail?(me.last_mail.provider||'Other mail · metadata only'):'—';
  const now=me?.server_time||Date.now();
  const wait=Math.ceil(Math.max((me?.last_scan||0)+15000-now,(me?.retry_at||0)-now,cooldown-Date.now(),0)/1000);
  $('scan').disabled=!enabled||scanning||wait>0;
  $('scan').textContent=scanning?'Scanning…':wait?'Retry in '+wait+' s':'Scan inbox now';
  const logs=me?.events||[], key=JSON.stringify(logs);
  if(key!==lastLog){
    lastLog=key;
    $('events').replaceChildren();
    if(!logs.length)$('events').textContent='Waiting for a supported alert.';
    for(const item of logs){
      const row=add($('events'),'div','');
      add(row,'small',stamp(item.at)+' · '+(item.provider||'Gmail')+' · '+item.source);
      add(row,'span',describe(item));
    }
  }
}
function orderLabel(o){
  if(o.status==='AMOUNT_MATCHED')return 'AMOUNT MATCHED';
  if(o.review?.state==='CHECKING_AMOUNT')return 'CHECKING';
  if(o.match_method==='MERCHANT_CONFIRMED')return 'PAID · MANUAL';
  if(o.review?.state==='CREDIT_DETECTED')return 'CREDIT DETECTED';
  return o.review?'REVIEW':o.status;
}
function renderOrder(o){
  if(!o)return;
  const reset=selected?.id!==o.id;
  if(reset||selected?.status!==o.status){
    $('verdict').textContent='';
    if(reset)$('tx').value='';
    $('qr').removeAttribute('src');
    if(o.status==='PENDING'){
      $('qr').src=o.qr_url;
      $('download').href=o.qr_url;
      $('download').download=o.id+'.png';
    }else $('download').removeAttribute('href');
  }
  selected=o;
  $('order').hidden=false;$('blank').hidden=true;
  const review=o.review;
  const matched=review?.state==='AMOUNT_MATCHED';
  const checking=review?.state==='CHECKING_AMOUNT';
  const unique=review?.state==='CREDIT_DETECTED'||matched;
  const manual=o.match_method==='MERCHANT_CONFIRMED';
  $('reviewCard').hidden=!review;
  $('bankConfirm').hidden=!unique;
  $('undoMatch').hidden=!matched;
  $('reviewTitle').textContent=matched?'Auto-matched by amount':checking?'Checking for other credits…':unique?'Credit detected · Check before confirming':'Multiple possible matches';
  $('reviewDetails').textContent=!review?'':(unique||checking)?
    [review.provider,review.payer||'Payer unavailable',review.tx,dateTime(review.received)].join(' · '):
    review.reason==='MULTIPLE_CREDITS'?'Several unassigned credits fit this order. Check their transaction IDs in Inbox activity.':
    review.reason==='MULTIPLE_OPEN_ORDERS'?'One credit fits several open orders. Check the payer and order history.':
    'More than one order or credit fits. No receipt was assigned.';
  $('reviewInfo').textContent=matched?'Receipt linked automatically. No order note was available. Check the payer in FamApp before delivery. Undo if unrelated.':
    checking?'Waiting for a complete Gmail sync. Do not pay again.':unique?
    'The email has no usable order note. Check the sender, amount, transaction ID and receiving account in your bank app. Do not pay again.':
    'No receipt has been assigned. Do not pay again.';
  $('state').textContent=orderLabel(o);
  $('state').className='badge '+(o.status==='PAID'?'bright':o.status==='PENDING'?'amber':'');
  $('qr').hidden=$('download').hidden=o.status!=='PENDING'||!!review;
  $('pending').hidden=o.status!=='PENDING';
  $('evidence').hidden=o.status==='PAID';
  $('total').textContent='₹'+o.amount;
  $('receiver').textContent=o.upi;
  $('reference').textContent=o.id;
  $('expires').textContent=o.status==='PENDING'?'Expires '+dateTime(o.expires):'Created '+dateTime(o.created);
  $('explain').textContent=review?'':manual?'Manually confirmed · '+o.tx+' · '+dateTime(o.confirmed_at):{
    PENDING:o.amount_match_until?'Exact amount matching until '+stamp(o.amount_match_until)+'. After that, missing notes require review.':'Waiting for an authenticated credit email. Missing payment note? Check Inbox activity for review.',
    PAID:'Matched '+o.tx+'. Check receipt in your bank before fulfilment.',
    EXPIRED:'Order expired. Do not use a previously downloaded QR.',
    CANCELLED:'Order cancelled. A downloaded QR may still send money. Do not use it.'
  }[o.status];
}
function renderOrders(list){
  const key=JSON.stringify([selected?.id,list]);
  if(key===lastOrders)return;
  lastOrders=key;
  const box=$('orders');box.replaceChildren();
  if(!list.length)box.textContent='No orders yet.';
  for(const o of list){
    const btn=add(box,'button','');
    btn.className=o.id===selected?.id?'active':'';
    add(btn,'span','₹'+o.amount);
    add(btn,'span',orderLabel(o)).className='badge';
    add(btn,'code',o.id);
    btn.onclick=()=>{revision++;renderOrder(o);renderOrders(list);reveal()};
  }
}
function reveal(){
  if(window.innerWidth<=800)$('state').scrollIntoView({block:'center'});
}
async function updateWorkspace(){
  monitor();
  if(!me)return;
  const start=revision;
  if(panelName==='payments'){
    const list=await request(api+'payments');
    if(start!==revision)return;
    let focus=list.find(x=>x.id===selected?.id);
    if(!focus&&selected)focus=await request(api+'payments/'+selected.id);
    if(start!==revision)return;
    renderOrder(focus||list[0]);renderOrders(list);
  }
  if(panelName==='inbox'){
    const list=await request(api+'transactions?limit=6'),key=JSON.stringify(list);
    if(key===lastCredits)return;
    lastCredits=key;
    $('credits').replaceChildren();
    if(!list.length)add($('credits'),'p','No supported credit emails recorded.');
    for(const item of list){
      const row=add($('credits'),'div','');row.className='entry';
      for(const text of ['₹'+(item.paise/100).toFixed(2),item.tx,item.provider,item.result.replaceAll('_',' ')])add(row,'span',text);
    }
  }
}
if(page==='dashboard'){
  for(const tab of document.querySelectorAll('[data-panel]')){
    tab.onclick=()=>{switchPanel(tab.dataset.panel);sync()};
  }
  $('configure').onclick=()=>switchPanel('prefs');
  $('qr').onerror=()=>{if(selected?.status==='PENDING')notice('QR unavailable. Check order status or refresh the page.')};
  $('generate').onsubmit=async e=>{
    e.preventDefault();
    if(creating||!me?.upi||!me.connected)return;
    const amount=$('amount').value.trim();
    if(!/^(0|[1-9]\d{0,8})(\.\d{1,2})?$/.test(amount)||Number(amount)<=0)
      return notice('Enter a positive INR amount with up to two decimal places.');
    if(!pendingId||pendingId.amount!==amount||pendingId.upi!==me.upi)
      pendingId={amount,upi:me.upi,key:crypto.randomUUID()};
    creating=true;monitor();notice('');
    try{
      const result=await request(api+'payments','POST',{amount},{'Idempotency-Key':pendingId.key});
      pendingId=null;revision++;renderOrder(result);reveal();await sync();
    }catch(err){notice(err.message)}
    finally{creating=false;monitor()}
  };
  action('scan',async()=>{
    scanning=true;monitor();$('scanResult').textContent='Looking for credit alerts…';
    try{
      const data=await request(api+'gmail/scan','POST');
      const summary=Object.entries(data.results).map(([key,n])=>n+' '+key.toLowerCase().replaceAll('_',' ')).join(', ');
      $('scanResult').textContent='Checked '+data.checked+' alerts'+(summary?' · '+summary:'')+(data.more?' · More alerts exist':'');
    }catch(e){$('scanResult').textContent=e.message}
    finally{scanning=false;cooldown=Date.now()+1500}
  });
  action('undoMatch',async()=>{
    const order=selected;
    if(order?.status!=='AMOUNT_MATCHED'||!confirm('Unlink this credit? This will not reverse any transfer.'))return;
    const result=await request(api+'payments/'+order.id+'/undo-amount-match','POST');
    revision++;if(selected?.id===order.id)renderOrder(result);
  });
  action('bankConfirm',async()=>{
    const order=selected, credit=order?.review;
    if(!['CREDIT_DETECTED','AMOUNT_MATCHED'].includes(credit?.state))return;
    const question='Have you checked ₹'+order.amount+' from '+(credit.payer||'this payer')+
      ' in your bank app? Confirm that '+credit.tx+' belongs to '+order.id+
      ' at '+order.upi+'. This will mark the order PAID · MANUAL.';
    if(!confirm(question))return;
    const result=await request(api+'payments/'+order.id+'/confirm-receipt','POST',{
      provider:credit.provider,transaction_id:credit.tx,bank_checked:true
    });
    revision++;
    if(selected?.id===order.id)renderOrder(result);
  });
  action('cancel',async()=>{
    const id=selected.id;
    if(!confirm('Cancel this order? A downloaded QR may still initiate a transfer.'))return;
    const result=await request(api+'payments/'+id+'/cancel','POST');
    revision++;if(selected.id===id)renderOrder(result);
  });
  action('copyRef',async()=>{await navigator.clipboard.writeText(selected.id);notice('Order reference copied.')});
  $('evidence').onsubmit=async e=>{
    e.preventDefault();
    if(!selected)return;
    const id=selected.id;
    $('compare').disabled=true;
    try{
      const result=await request(api+'payments/'+id+'/verify','POST',{transaction_id:$('tx').value.trim()});
      if(selected.id===id){
        revision++;renderOrder(result.order);
        $('verdict').textContent=result.evidence.replaceAll('_',' ')+' · '+describe({code:result.evidence});
      }
    }catch(err){notice(err.message)}
    finally{$('compare').disabled=false}
  };
  action('run',async()=>{
    const route=$('route').value;
    if(route==='current'&&!selected)return notice('Select an order in Payment QR first.');
    const path=route==='current'?api+'payments/'+selected.id:route;
    const started=performance.now();
    $('endpoint').textContent='GET '+path;
    $('response').textContent='Sending…';$('httpStatus').textContent='';
    try{
      const result=await fetch(path,{mode:'same-origin',redirect:'error'});
      const data=await result.json();
      $('httpStatus').textContent='HTTP '+result.status+' · '+Math.round(performance.now()-started)+' ms';
      $('response').textContent=JSON.stringify(data,null,2);
    }catch(e){$('response').textContent='Request failed. Check the API connection.'}
  });
}

sync();
if(page!=='home')setInterval(()=>{if(!document.hidden)sync()},2000);
