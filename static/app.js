const list=document.getElementById('ruleList');
let rules=window.INITIAL_RULES||[];
function esc(v){return String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function renderRules(){if(!list)return;list.innerHTML='';rules.forEach((r,i)=>{let row=document.createElement('div');row.className='rule-row';row.innerHTML=`<input aria-label="Rule name" class="rlabel" value="${esc(r.label)}" placeholder="Rule name"><select class="rop"><option ${r.operator==='>='?'selected':''} value=">=">at least ≥</option><option ${r.operator==='<='?'selected':''} value="<=">at most ≤</option><option ${r.operator==='=='?'selected':''} value="==">equals</option></select><input class="rvalue" type="text" value="${esc(r.value)}" placeholder="Value"><input class="runit" value="${esc(r.unit||'')}" placeholder="Unit"><button class="remove" type="button" aria-label="Remove rule">×</button>`;row.querySelectorAll('input,select').forEach(el=>el.addEventListener('input',()=>{r.label=row.querySelector('.rlabel').value;r.operator=row.querySelector('.rop').value;let val=row.querySelector('.rvalue').value;r.value=val===''?0:(isNaN(Number(val))?val:Number(val));r.unit=row.querySelector('.runit').value;document.getElementById('rulesJson').value=JSON.stringify(rules)}));row.querySelector('.remove').onclick=()=>{rules.splice(i,1);renderRules()};list.appendChild(row)});const target=document.getElementById('rulesJson');if(target)target.value=JSON.stringify(rules);}
renderRules();
const add=document.getElementById('addRule');if(add)add.onclick=()=>{rules.push({key:'custom_'+Date.now(),label:'New requirement',operator:'>=',value:1,unit:'',evidence:[]});renderRules()};
const save=document.getElementById('saveRules');if(save)save.addEventListener('click',()=>{document.getElementById('rulesJson').value=JSON.stringify(rules)});
const files=document.getElementById('files');if(files)files.addEventListener('change',()=>{document.getElementById('fileNames').textContent=[...files.files].map(f=>f.name).join(', ')||'No files selected'});
const dz=document.querySelector('.dropzone');if(dz&&files){['dragenter','dragover'].forEach(e=>dz.addEventListener(e,x=>{x.preventDefault();dz.classList.add('drag')}));['dragleave','drop'].forEach(e=>dz.addEventListener(e,x=>{x.preventDefault();dz.classList.remove('drag')}));dz.addEventListener('drop',e=>{files.files=e.dataTransfer.files;files.dispatchEvent(new Event('change'))})}

// Do not clean a workspace during an intentional form POST (upload/analyze/rules).
let intentionalSubmit=false;
document.querySelectorAll('form').forEach(form=>form.addEventListener('submit',()=>{intentionalSubmit=true}));
window.addEventListener('pagehide',()=>{
  if(intentionalSubmit || !window.PROOFPACK_WORKSPACE) return;
  const data=new FormData(); data.append('workspace_id',window.PROOFPACK_WORKSPACE);
  navigator.sendBeacon('/cleanup',data);
});
