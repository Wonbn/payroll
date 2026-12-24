// Runs the payroll program in this browser and keeps its data in the signed-in user's own Google Drive.
import {CLIENT_ID,ALLOWED_EMAILS_SHA256} from './config.js?v=4';
const API='https://www.googleapis.com';
const SCOPE='https://www.googleapis.com/auth/drive.file';   // only files this program created
const FILE='payroll_data.zip',FOLDER='FEM LAB PAYROLL';
const WHEELS=["annotated_doc-0.0.4-py3-none-any.whl", "annotated_types-0.7.0-py3-none-any.whl", "anyio-4.13.0-py3-none-any.whl", "et_xmlfile-2.0.0-py3-none-any.whl", "fastapi-0.136.1-py3-none-any.whl", "idna-3.11-py3-none-any.whl", "openpyxl-3.1.5-py2.py3-none-any.whl", "pydantic-2.12.5-py3-none-any.whl", "pydantic_core-2.41.5-cp314-cp314-pyemscripten_2026_0_wasm32.whl", "python_multipart-0.0.32-py3-none-any.whl", "sniffio-1.3.1-py3-none-any.whl", "starlette-1.0.0-py3-none-any.whl", "typing_extensions-4.15.0-py3-none-any.whl", "typing_inspection-0.4.2-py3-none-any.whl"];
const $=id=>document.getElementById(id);
const nativeFetch=window.fetch.bind(window);
let token=JSON.parse(sessionStorage.getItem('payroll_token')||'null');   // {value,expires}; Google ends it after an hour
let file=null,revision='',saved=null,py=null,queue=Promise.resolve(),busy=0;

const sha256=async text=>[...new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(text)))].map(b=>b.toString(16).padStart(2,'0')).join('');
function forget(){token=null;sessionStorage.removeItem('payroll_token');}

async function drive(path,opts={}){
  const r=await nativeFetch(API+path,{cache:'no-store',...opts,headers:{Authorization:`Bearer ${token?.value}`,...opts.headers}});
  if(r.status===401){forget();throw new Error('구글 로그인이 만료되었습니다. 다시 로그인해 주세요.');}
  if(!r.ok)throw new Error(`구글 드라이브 요청이 실패했습니다. (${r.status}) 잠시 후 다시 시도해 주세요.`);
  return r;
}

// Must be called straight from a click: browsers block the Google window otherwise.
function signIn(){
  return new Promise((ok,no)=>{
    if(!CLIENT_ID)return no(new Error('아직 구글 로그인 설정이 끝나지 않았습니다.'));
    if(!window.google?.accounts?.oauth2)return no(new Error('구글 로그인을 불러오지 못했습니다. 인터넷 연결이나 광고 차단 프로그램을 확인해 주세요.'));
    google.accounts.oauth2.initTokenClient({client_id:CLIENT_ID,scope:SCOPE,prompt:'',
      callback:async r=>{
        try{
          if(r.error)throw new Error('구글 로그인이 완료되지 않았습니다.');
          if(!google.accounts.oauth2.hasGrantedAllScopes(r,SCOPE))throw new Error('구글 드라이브 권한을 허용해야 사용할 수 있습니다.');
          token={value:r.access_token,expires:Date.now()+Number(r.expires_in)*1000};
          const {user}=await (await drive('/drive/v3/about?fields=user(emailAddress)')).json();
          if(!ALLOWED_EMAILS_SHA256.includes(await sha256(user.emailAddress.toLowerCase())))throw new Error('접속이 허용되지 않은 구글 계정입니다. 등록된 계정으로 로그인해 주세요.');
          sessionStorage.setItem('payroll_token',JSON.stringify(token));ok();
        }catch(err){forget();no(err);}
      },
      error_callback:()=>no(new Error('구글 로그인 창이 닫혔거나 차단되었습니다.'))}).requestAccessToken();
  });
}

const signedIn=()=>token&&token.expires-Date.now()>120000;

// Before saving with an old login, ask for one click so the entry on screen is not lost.
function renewLogin(){
  if(signedIn())return Promise.resolve();
  return new Promise((ok,no)=>{
    const d=document.createElement('dialog');d.className='about-dialog';
    d.innerHTML='<h3>구글 로그인을 다시 확인해 주세요</h3><p>보안을 위해 약 1시간마다 확인합니다. 입력한 내용은 그대로 있습니다.</p><p class="login-error hidden" role="alert"></p><div class="actionbar"><button type="button" class="primary">다시 로그인하고 저장</button><button type="button">취소</button></div>';
    const [go,cancel]=d.querySelectorAll('button'),error=d.querySelector('.login-error');
    const close=()=>{d.close();d.remove();};
    go.onclick=()=>signIn().then(()=>{close();ok();},err=>{error.textContent=err.message;error.classList.remove('hidden');});
    cancel.onclick=d.oncancel=()=>{close();no(new Error('로그인하지 않아 저장하지 않았습니다.'));};
    document.body.append(d);d.showModal();
  });
}

async function findData(){
  const q=encodeURIComponent(`name='${FILE}' and trashed=false`);
  const {files}=await (await drive(`/drive/v3/files?q=${q}&fields=files(id,headRevisionId)`)).json();
  if(files.length>1)throw new Error(`구글 드라이브에 ${FILE} 파일이 여러 개 있습니다. 사용할 파일 하나만 남겨 주세요.`);
  return files[0];
}

async function readData(found){
  file=found.id;revision=found.headRevisionId;   // that exact version, even if another device saves meanwhile
  return new Uint8Array(await (await drive(`/drive/v3/files/${file}/revisions/${revision}?alt=media`)).arrayBuffer());
}

async function createData(bytes){
  const meta=body=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const folder=await (await drive('/drive/v3/files?fields=id',meta({name:FOLDER,mimeType:'application/vnd.google-apps.folder'}))).json();
  const form=new FormData();
  form.append('metadata',new Blob([JSON.stringify({name:FILE,parents:[folder.id]})],{type:'application/json'}));
  form.append('file',new Blob([bytes],{type:'application/zip'}));
  const made=await (await drive('/upload/drive/v3/files?uploadType=multipart&fields=id,headRevisionId',{method:'POST',body:form})).json();
  file=made.id;revision=made.headRevisionId;saved=bytes;
}

async function dailyBackup(){
  const day=new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Seoul'}),name=`payroll_backup_${day}.zip`;
  const {files}=await (await drive(`/drive/v3/files?q=${encodeURIComponent(`name='${name}' and trashed=false`)}&fields=files(id)`)).json();
  if(!files.length)await drive(`/drive/v3/files/${file}/copy`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});
}

// shortcut: Drive has no conditional write, so two devices saving within the same second could still collide;
// the lock covers tabs of this browser. Move to a server if several people start editing.
const writeData=bytes=>navigator.locks.request('payroll-save',async()=>{
  const now=await (await drive(`/drive/v3/files/${file}?fields=headRevisionId,trashed`)).json();
  if(now.trashed)throw new Error('구글 드라이브의 데이터 파일이 휴지통에 있어 저장하지 않았습니다. 드라이브에서 복원해 주세요.');
  if(now.headRevisionId!==revision)throw new Error('다른 창이나 기기에서 먼저 저장한 내용이 있어 저장하지 않았습니다. 새로고침한 뒤 다시 입력해 주세요.');
  await dailyBackup();   // yesterday's data is kept before today's first save
  const r=await drive(`/upload/drive/v3/files/${file}?uploadType=media&fields=headRevisionId`,{method:'PATCH',headers:{'Content-Type':'application/zip'},body:bytes});
  revision=(await r.json()).headRevisionId;saved=bytes;
});

const json=(data,status=200)=>new Response(JSON.stringify(data),{status,headers:{'Content-Type':'application/json'}});

async function run(request){
  const url=new URL(request.url),body=new Uint8Array(await request.arrayBuffer()),writes=!['GET','HEAD'].includes(request.method);
  if(writes)try{await renewLogin();}catch(err){return json({detail:err.message},409);}
  const proxy=await py.globals.get('handle')(request.method,url.pathname,url.search.slice(1),[...request.headers],body);
  const [status,headers,data,changed]=proxy.toJs({create_proxies:false});proxy.destroy();
  if(changed&&writes){
    const packed=py.globals.get('pack')(),bytes=packed.toJs();packed.destroy();
    try{await writeData(bytes);}
    catch(err){   // screen and storage must agree
      py.globals.get('load')(saved);
      return json({detail:err instanceof TypeError?'인터넷 연결 문제로 저장하지 못했습니다. 새로고침해 저장 여부를 확인한 뒤 다시 시도해 주세요.':err.message},409);
    }
  }
  return new Response(data.length?data:null,{status,headers});
}

function localFetch(input,opts){
  const request=new Request(input,opts),path=new URL(request.url).pathname;
  if(!path.startsWith('/api/'))return nativeFetch(input,opts);
  if(path==='/api/auth/status')return Promise.resolve(json({pin_set:true,unlocked:true,users:[]}));
  if(path==='/api/auth/lock'){forget();location.reload();return new Promise(()=>{});}
  if(path==='/api/changes')return Promise.resolve(json({rev:0,changed_by:null}));   // other devices are caught when saving
  busy++;
  const result=queue.then(()=>run(request)).finally(()=>{busy--;});
  queue=result.catch(()=>{});
  return result;
}

async function download(url){
  const r=await localFetch(url);
  if(!r.ok){alert((await r.json().catch(()=>({}))).detail||'파일을 만들지 못했습니다.');return;}
  const d=r.headers.get('content-disposition')||'',utf=/filename\*=utf-8''([^;]+)/i.exec(d),plain=/filename="?([^";]+)/i.exec(d);
  const a=document.createElement('a');a.href=URL.createObjectURL(await r.blob());
  a.download=utf?decodeURIComponent(utf[1]):plain?plain[1]:'payroll.xlsx';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
}

const step=text=>{$('gate-text').textContent=text;};

async function bootPython(bytes){
  step('프로그램을 준비하고 있습니다. 처음에는 시간이 조금 걸립니다…');
  if(!py){
    const {loadPyodide}=await import('./runtime/pyodide.mjs');
    const ready=await loadPyodide({indexURL:new URL('./runtime/',import.meta.url).href});
    await ready.loadPackage(WHEELS.map(w=>new URL(`./runtime/${w}`,import.meta.url).href),{messageCallback:()=>{}});
    ready.FS.mkdirTree('/work/app/static');
    const [app,schema,bridge]=await Promise.all(['app/app.py','app/schema.sql','bridge.py'].map(text));
    ready.FS.writeFile('/work/app/app.py',app);ready.FS.writeFile('/work/app/schema.sql',schema);ready.runPython(bridge);py=ready;
  }
  py.globals.get('load')(bytes);py.globals.get('start')();
}
async function text(path){const r=await nativeFetch(path,{cache:'no-cache'});if(!r.ok)throw new Error(`프로그램 파일을 받지 못했습니다. (${path})`);return r.text();}

async function showProgram(){
  window.payrollWeb={download};window.fetch=localFetch;
  document.addEventListener('click',e=>{const a=e.target.closest?.('a[href^="/api/"]');if(a&&!e.defaultPrevented){e.preventDefault();download(a.getAttribute('href'));}});
  addEventListener('beforeunload',e=>{if(busy)e.preventDefault();});
  const doc=new DOMParser().parseFromString((await text('app/static/index.html')).replaceAll('"/static/','"app/static/'),'text/html');
  doc.querySelectorAll('script').forEach(s=>s.remove());
  document.body.replaceChildren(...doc.body.childNodes);$('change-pin').classList.add('hidden');
  const script=document.createElement('script');script.src=`app/static/app.js?t=${Date.now()}`;document.body.append(script);
}

function show(id){for(const x of ['gate-login','gate-setup'])$(x).classList.toggle('hidden',x!==id);}
async function attempt(work,back){
  show('');$('gate-error').classList.add('hidden');
  try{await work();}
  catch(err){
    console.error(err);step('등록된 구글 계정으로 로그인하세요.');show(token?back:'gate-login');
    $('gate-error').textContent=err instanceof TypeError?'연결하지 못했습니다. 인터넷 연결을 확인해 주세요.':err.message;$('gate-error').classList.remove('hidden');
  }
}
async function open(){
  step('구글 드라이브에서 데이터를 확인하고 있습니다…');
  const found=await findData();
  if(!found){step('처음 한 번만 데이터 파일(payroll_data.zip)을 선택해 주세요. 구글 드라이브에 저장됩니다.');show('gate-setup');return;}
  const bytes=await readData(found);await bootPython(bytes);saved=bytes;await showProgram();
}
$('gate-login').onclick=()=>attempt(async()=>{step('구글 로그인 창을 확인해 주세요…');await signIn();await open();},'gate-login');
$('gate-setup').onsubmit=e=>{
  e.preventDefault();const picked=$('gate-file').files[0];
  attempt(async()=>{
    const bytes=new Uint8Array(await picked.arrayBuffer());
    try{await bootPython(bytes);}catch(err){if(err.name!=='PythonError')throw err;console.error(err);throw new Error('인건비 데이터 파일이 아닙니다. payroll_data.zip을 선택해 주세요.');}
    if(await findData())throw new Error('이미 저장된 데이터가 있습니다. 새로고침해 주세요.');
    await createData(bytes);await showProgram();
  },'gate-setup');
};
if(signedIn())attempt(open,'gate-login');
