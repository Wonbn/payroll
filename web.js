// Runs the payroll program in this browser and keeps its data in a private GitHub repository.
import {DATA_REPO} from './config.js';
const API='https://api.github.com';
const FILE='payroll_data.zip';
const WHEELS=["annotated_doc-0.0.4-py3-none-any.whl", "annotated_types-0.7.0-py3-none-any.whl", "anyio-4.13.0-py3-none-any.whl", "et_xmlfile-2.0.0-py3-none-any.whl", "fastapi-0.136.1-py3-none-any.whl", "idna-3.11-py3-none-any.whl", "openpyxl-3.1.5-py2.py3-none-any.whl", "pydantic-2.12.5-py3-none-any.whl", "pydantic_core-2.41.5-cp314-cp314-pyemscripten_2026_0_wasm32.whl", "python_multipart-0.0.32-py3-none-any.whl", "sniffio-1.3.1-py3-none-any.whl", "starlette-1.0.0-py3-none-any.whl", "typing_extensions-4.15.0-py3-none-any.whl", "typing_inspection-0.4.2-py3-none-any.whl"];
const $=id=>document.getElementById(id);
const nativeFetch=window.fetch.bind(window);
let key='',sha='',saved=null,py=null,queue=Promise.resolve(),busy=0;

const github=(path,opts={})=>nativeFetch(`${API}/repos/${DATA_REPO}${path}`,{cache:'no-store',...opts,
  headers:{Authorization:`Bearer ${key}`,'X-GitHub-Api-Version':'2022-11-28',Accept:'application/vnd.github+json',...opts.headers}});

async function readData(){
  const r=await github('/contents/');
  if(r.status===401)throw new Error('접속 열쇠가 올바르지 않거나 만료되었습니다.');
  if(!r.ok)throw new Error(`이 열쇠로는 데이터를 열 수 없습니다. (${r.status})`);
  const entry=(await r.json()).find(x=>x.name===FILE);
  if(!entry)throw new Error(`데이터 저장소에 ${FILE} 파일이 없습니다.`);
  const blob=await github(`/git/blobs/${entry.sha}`,{headers:{Accept:'application/vnd.github.raw+json'}});
  if(!blob.ok)throw new Error(`데이터를 받지 못했습니다. (${blob.status})`);
  return {sha:entry.sha,bytes:new Uint8Array(await blob.arrayBuffer())};
}

const base64=bytes=>new Promise((ok,no)=>{const f=new FileReader();f.onload=()=>ok(f.result.split(',')[1]);f.onerror=no;f.readAsDataURL(new Blob([bytes]));});

// GitHub refuses the write unless `sha` is still the latest version, so another device is never overwritten.
async function writeData(bytes){
  const stamp=new Date().toLocaleString('ko-KR',{timeZone:'Asia/Seoul'});
  let r;
  try{r=await github(`/contents/${FILE}`,{method:'PUT',body:JSON.stringify({message:`저장 ${stamp}`,content:await base64(bytes),sha})});}
  catch{throw new Error('인터넷 연결 문제로 저장하지 못했습니다. 새로고침해 저장 여부를 확인한 뒤 다시 시도해 주세요.');}
  if(r.status===409||r.status===422)throw new Error('다른 창이나 기기에서 먼저 저장한 내용이 있어 저장하지 않았습니다. 새로고침한 뒤 다시 입력해 주세요.');
  if(r.status===401||r.status===403||r.status===404)throw new Error('이 열쇠에는 저장 권한이 없어 저장하지 못했습니다.');
  if(!r.ok)throw new Error(`GitHub에 저장하지 못했습니다. (${r.status}) 잠시 후 다시 시도해 주세요.`);
  sha=(await r.json()).content.sha;saved=bytes;
}

const json=(data,status=200)=>new Response(JSON.stringify(data),{status,headers:{'Content-Type':'application/json'}});

async function run(request){
  const url=new URL(request.url),body=new Uint8Array(await request.arrayBuffer());
  const proxy=await py.globals.get('handle')(request.method,url.pathname,url.search.slice(1),[...request.headers],body);
  const [status,headers,data,changed]=proxy.toJs({create_proxies:false});proxy.destroy();
  if(changed&&!['GET','HEAD'].includes(request.method)){
    const packed=py.globals.get('pack')(),bytes=packed.toJs();packed.destroy();
    try{await writeData(bytes);}
    catch(err){py.globals.get('load')(saved);return json({detail:err.message},409);}   // screen and storage must agree
  }
  return new Response(data.length?data:null,{status,headers});
}

function localFetch(input,opts){
  const request=new Request(input,opts),path=new URL(request.url).pathname;
  if(!path.startsWith('/api/'))return nativeFetch(input,opts);
  if(path==='/api/auth/status')return Promise.resolve(json({pin_set:true,unlocked:true,users:[]}));
  if(path==='/api/auth/lock'){localStorage.removeItem('payroll_key');sessionStorage.removeItem('payroll_key');location.reload();return new Promise(()=>{});}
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

async function start(){
  const step=text=>{$('gate-text').textContent=text;};
  step('데이터를 확인하고 있습니다…');
  const data=await readData();sha=data.sha;saved=data.bytes;
  step('프로그램을 준비하고 있습니다. 처음에는 시간이 조금 걸립니다…');
  const {loadPyodide}=await import('./runtime/pyodide.mjs');
  py=await loadPyodide({indexURL:new URL('./runtime/',import.meta.url).href});
  await py.loadPackage(WHEELS.map(w=>new URL(`./runtime/${w}`,import.meta.url).href),{messageCallback:()=>{}});
  py.FS.mkdirTree('/work/app/static');
  const text=async path=>{const r=await nativeFetch(path,{cache:'no-cache'});if(!r.ok)throw new Error(`프로그램 파일을 받지 못했습니다. (${path})`);return r.text();};
  const [app,schema,bridge,page]=await Promise.all(['app/app.py','app/schema.sql','bridge.py','app/static/index.html'].map(text));
  py.FS.writeFile('/work/app/app.py',app);py.FS.writeFile('/work/app/schema.sql',schema);
  py.runPython(bridge);py.globals.get('load')(saved);py.globals.get('start')();

  window.payrollWeb={repo:DATA_REPO,download};window.fetch=localFetch;
  document.addEventListener('click',e=>{const a=e.target.closest?.('a[href^="/api/"]');if(a&&!e.defaultPrevented){e.preventDefault();download(a.getAttribute('href'));}});
  addEventListener('beforeunload',e=>{if(busy)e.preventDefault();});
  const doc=new DOMParser().parseFromString(page.replaceAll('"/static/','"app/static/'),'text/html');
  doc.querySelectorAll('script').forEach(s=>s.remove());
  document.body.replaceChildren(...doc.body.childNodes);$('change-pin').classList.add('hidden');
  const script=document.createElement('script');script.src=`app/static/app.js?t=${Date.now()}`;document.body.append(script);
}

async function enter(){
  $('gate-form').classList.add('hidden');$('gate-error').classList.add('hidden');
  try{await start();return true;}
  catch(err){
    console.error(err);localStorage.removeItem('payroll_key');sessionStorage.removeItem('payroll_key');
    $('gate-text').textContent='교수님의 접속 열쇠를 입력해 주세요.';$('gate-form').classList.remove('hidden');
    $('gate-error').textContent=err instanceof TypeError?'연결하지 못했습니다. 인터넷 연결을 확인해 주세요.':err.message;$('gate-error').classList.remove('hidden');return false;
  }
}
$('gate-form').onsubmit=async e=>{
  e.preventDefault();key=$('gate-key').value.trim();const remember=$('gate-remember').checked;
  if(await enter())(remember?localStorage:sessionStorage).setItem('payroll_key',key);
};
key=localStorage.getItem('payroll_key')||sessionStorage.getItem('payroll_key')||'';
if(key)enter();
