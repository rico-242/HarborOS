'use strict';
let zfsUploading=false;
async function zfsSummary(){
 try{
  const v=await api('/api/zfs-pools');
  return `<section class="preferences-card"><div class="detail"><strong>TrueNAS / ZFS pools</strong><button class="button secondary" data-action="zfs-pools">Import existing pool</button></div><p>${v.support.installed&&v.support.module?`${v.available.length} pool(s) available · ${v.imported.filter(p=>p.managed).length} managed import(s)`:'Enable OpenZFS support to discover existing pools.'}</p>${v.restore_errors.map(e=>`<p class="notice warning">${E(e)}</p>`).join('')}</section>`;
 }catch{return '<section class="preferences-card"><button class="button secondary" data-action="zfs-pools">TrueNAS / ZFS pool import</button></section>';}
}
async function zfsPoolsDialog(){
 const v=await api('/api/zfs-pools');
 const available=v.available.map(p=>`<section class="preferences-card"><h3>${E(p.name)} <span class="pill">${E(p.health)}</span></h3><p>Pool identity: ${E(p.id)}</p><p>${E(p.compatibility)}</p>${p.missing.length?`<p class="notice warning">Missing or unavailable members: ${p.missing.map(m=>E(m.device)+' · '+E(m.state)).join(', ')}</p>`:''}<details><summary>Health, compatibility and member disks</summary><pre class="file-text-preview">${E(p.detail+'\n\n'+p.topology)}</pre></details><button type="button" class="button primary" data-action="zfs-import" data-id="${E(p.id)}" data-name="${E(p.name)}" ${p.importable?'':'disabled'}>Review read-only import</button></section>`).join('');
 const imported=v.imported.map(p=>`<section class="preferences-card"><div class="detail"><strong>${E(p.name)}</strong><span class="pill">${E(p.health)} · ${p.managed?(p.mode==='rw'?'Read/write':'Read-only'):'Managed outside Harbour'}</span></div>${p.size?`<p>${bytes(p.used)} used / ${bytes(p.size)}</p>`:''}${p.error?`<p class="notice warning">${E(p.error)}</p>`:''}${p.managed?`<div class="actions"><button type="button" class="button secondary" data-action="zfs-mode" data-id="${E(p.id)}" data-mode="${p.mode==='ro'?'readwrite':'readonly'}">${p.mode==='ro'?'Enable read/write':'Make read-only'}</button><button type="button" class="text-button" data-action="zfs-export" data-id="${E(p.id)}">Export / disconnect</button></div>${p.datasets.map(d=>`<div class="detail"><span><strong>${E(d.name)}</strong><small>${d.locked?'Locked · '+E(d.keyformat):bytes(d.used)+' used'}${d.readonly?' · Dataset read-only':''}</small></span>${d.locked?`<button type="button" class="button secondary" data-action="zfs-unlock" data-id="${E(p.id)}" data-dataset="${E(d.id)}" data-name="${E(d.name)}" data-root="${E(d.encryptionroot)}" data-format="${E(d.keyformat)}">Unlock</button>`:`<button type="button" class="button secondary" data-action="zfs-browse" data-id="${E(p.id)}" data-dataset="${E(d.id)}" ${d.canmount==='off'?'disabled':''}>${d.canmount==='off'?'Container dataset':'Browse files'}</button>`}</div>`).join('')}`:''}</section>`).join('');
 dialog('TrueNAS / ZFS pools',`<div class="zfs-panel"><p>Import an existing pool without formatting or changing its layout. Start read-only to inspect its files, then enable writing separately.</p><p class="small">${E(v.support.note)}</p>${!v.support.installed||!v.support.module?'<p>OpenZFS installs signed Debian packages and a kernel module. The official Debian contrib repository is enabled. Pool imports remain under your control.</p><button type="button" class="button primary" data-action="zfs-support">Install / enable OpenZFS support</button>':''}<div class="actions"><button type="button" class="button secondary" data-action="zfs-pools">Refresh discovery</button>${v.saved.length?'<button type="button" class="button secondary" data-action="zfs-restore">Restore approved imports</button>':''}</div>${v.restore_errors.map(e=>`<p class="notice warning">${E(e)}</p>`).join('')}${v.scan_error?`<p class="notice warning">${E(v.scan_error)}</p>`:''}<h3>Imported pools</h3>${imported||'<p>No pools imported.</p>'}<h3>Discovered pools</h3>${available||'<p>No exported pools detected. Connect the member disks and export the pool from its previous server first.</p>'}<p class="small">Encrypted datasets need their keys again after a reboot. Keys are never saved by Harbour. Existing permissions are preserved; shares and apps are not automatically migrated.</p></div>`,'Done',async()=>{});
}
function zfsConfirm(title,id,action,phrase,message){
 if(zfsUploading)throw new Error('Finish the current upload before changing pool access.');
 dialog(title,`<p>${E(message)}</p><label class="pref-row"><span>I have reviewed the pool identity and requested action.</span><input name="acknowledge" type="checkbox" required></label><label>Type ${E(phrase)}<input name="confirmation" required autocomplete="off"></label>`,'Confirm',async data=>{
  await api('/api/zfs-action',{id,action,confirmation:data.get('confirmation'),acknowledge:data.has('acknowledge')});await zfsPoolsDialog();return false;
 });
}
async function zfsBrowse(id,dataset,path=''){
 const value=await api(`/api/zfs-files?id=${encodeURIComponent(id)}&dataset=${encodeURIComponent(dataset)}&path=${encodeURIComponent(path)}`);
 const attrs=`data-id="${E(id)}" data-dataset="${E(dataset)}"`;
 dialog('ZFS files · '+(value.readonly?'Read-only':'Read/write'),`<p class="mono">/${E(path)}</p><div class="actions"><button type="button" class="text-button" data-action="zfs-pools">Pools</button>${path?`<button type="button" class="text-button" data-action="zfs-browse" ${attrs} data-path="${E(path.split('/').slice(0,-1).join('/'))}">Back</button>`:''}${!value.readonly?`<button type="button" class="button primary" data-action="zfs-upload">Upload files</button><button type="button" class="button secondary" data-action="zfs-folder" ${attrs} data-path="${E(path)}">New folder</button><input id="zfs-upload-input" type="file" multiple hidden>`:''}</div><p id="zfs-upload-status" role="status"></p><progress id="zfs-upload-progress" max="100" value="0" hidden></progress>${value.entries.map(e=>{const relative=[path,e.name].filter(Boolean).join('/');return `<div class="detail"><span>${E(e.name)}</span><span class="actions">${e.directory?`<button type="button" class="text-button" data-action="zfs-browse" ${attrs} data-path="${E(relative)}">Open</button>`:`<a class="button secondary" download href="/api/zfs-download?id=${encodeURIComponent(id)}&dataset=${encodeURIComponent(dataset)}&path=${encodeURIComponent(relative)}">Download · ${bytes(e.size)}</a>`}${!value.readonly?`<button type="button" class="text-button" data-action="zfs-rename" ${attrs} data-path="${E(relative)}" data-name="${E(e.name)}">Rename</button><button type="button" class="text-button" data-action="zfs-delete" ${attrs} data-path="${E(relative)}" data-name="${E(e.name)}">Delete</button>`:''}</span></div>`;}).join('')||'<p>This folder is empty.</p>'}`,'Done',async()=>{if(zfsUploading)throw new Error('Wait for the upload to finish.');});
 const input=document.getElementById('zfs-upload-input');
 if(input)input.onchange=()=>zfsUploadFiles(id,dataset,path,[...input.files]).catch(e=>toast(e.message,true));
}
async function zfsUploadFiles(id,dataset,path,files){
 if(zfsUploading)throw new Error('An upload is already running.');
 zfsUploading=true;
 try{
  let completed=0;const total=files.reduce((n,f)=>n+f.size,0);
  for(const file of files)await new Promise((resolve,reject)=>{
   const xhr=new XMLHttpRequest();xhr.open('POST',`/api/zfs-upload?id=${encodeURIComponent(id)}&dataset=${encodeURIComponent(dataset)}&path=${encodeURIComponent(path)}&name=${encodeURIComponent(file.name)}`);xhr.setRequestHeader('Content-Type','application/octet-stream');xhr.setRequestHeader('X-Harbor-CSRF',csrf);
   xhr.upload.onprogress=e=>{const progress=document.getElementById('zfs-upload-progress'),status=document.getElementById('zfs-upload-status');if(progress){progress.hidden=false;progress.value=total?100*(completed+e.loaded)/total:100;}if(status)status.textContent=`${file.name} · ${bytes(completed+e.loaded)} / ${bytes(total)}`;};
   xhr.onload=()=>{if(xhr.status>=200&&xhr.status<300){completed+=file.size;resolve();}else{try{reject(new Error(JSON.parse(xhr.responseText).error));}catch{reject(new Error('Upload failed.'));}}};xhr.onerror=()=>reject(new Error('Upload interrupted.'));xhr.send(file);
  });
  toast('Upload completed.');await zfsBrowse(id,dataset,path);
 }finally{zfsUploading=false;}
}
document.addEventListener('click',event=>{
 const t=event.target.closest('[data-action]');if(!t)return;const {action,id,dataset}=t.dataset;
 if(!action.startsWith('zfs-'))return;
 (async()=>{
  if(action==='zfs-pools')await zfsPoolsDialog();
  if(action==='zfs-support')openProcess(await api('/api/zfs-support',{}));
  if(action==='zfs-restore'){await api('/api/zfs-restore',{});await zfsPoolsDialog();}
  if(action==='zfs-import')zfsConfirm('Import '+t.dataset.name,id,'import','IMPORT '+id,'The existing pool will open read-only. No disks are erased and no ZFS feature flags are upgraded. Export it from its previous server before proceeding.');
  if(action==='zfs-mode')zfsConfirm('Change pool access',id,t.dataset.mode,(t.dataset.mode==='readwrite'?'WRITE ':'READONLY ')+id,'Harbour will unmount its datasets and reimport this pool in the selected mode. Open files can prevent this. Enabling writing allows changes to your existing files.');
  if(action==='zfs-export')zfsConfirm('Export existing pool',id,'export','EXPORT '+id,'Unmount this pool and remove its automatic-import approval. Its data is retained.');
  if(action==='zfs-browse')await zfsBrowse(id,dataset,t.dataset.path||'');
  if(action==='zfs-upload')document.getElementById('zfs-upload-input')?.click();
  if(action==='zfs-unlock'){
   if(t.dataset.root!==t.dataset.name)throw new Error('Unlock the encryption root first: '+t.dataset.root);
   dialog('Unlock '+t.dataset.name,`<p>Format: ${E(t.dataset.format)}. Supply your existing key; Harbour never saves it. Raw key files are accepted directly. TrueNAS JSON key exports are supported for hexadecimal keys.</p><label>Passphrase / key<input name="secret" type="password" autocomplete="off"></label><label>Or choose key file<input id="zfs-key-file" type="file"></label>`,'Unlock',async data=>{
    let secret=String(data.get('secret')||'');const file=document.getElementById('zfs-key-file')?.files[0];
    if(file){if(file.size>16384)throw new Error('Key files must be smaller than 16 KiB.');if(t.dataset.format==='raw'){const b=new Uint8Array(await file.arrayBuffer());secret=btoa(String.fromCharCode(...b));}else{secret=(await file.text()).trim();if(secret.startsWith('{')){const parsed=JSON.parse(secret);secret=parsed[t.dataset.name]||parsed.key||'';if(typeof secret!=='string')throw new Error('This file does not contain the selected dataset key.');}}}
    await api('/api/zfs-unlock',{id,dataset,secret});data.set('secret','');await zfsPoolsDialog();return false;
   });
  }
  if(action==='zfs-folder'||action==='zfs-rename'||action==='zfs-delete'){
   const remove=action==='zfs-delete',rename=action==='zfs-rename',path=t.dataset.path||'';
   dialog(remove?'Permanently delete item':rename?'Rename item':'New folder',remove?`<p>This permanently removes ${E(t.dataset.name)}. Imported pools do not use Harbour’s recycle bin.</p><label>Type DELETE ${E(t.dataset.name)}<input name="confirmation" required></label>`:`<label>Name<input name="name" value="${rename?E(t.dataset.name):''}" required></label>`,remove?'Delete':rename?'Rename':'Create',async data=>{
    await api('/api/zfs-file-action',{pool:id,id:dataset,path,operation:remove?'delete':rename?'rename':'mkdir',name:data.get('name'),confirmation:data.get('confirmation')});await zfsBrowse(id,dataset,rename||remove?path.split('/').slice(0,-1).join('/'):path);return false;
   });
  }
 })().catch(error=>toast(error.message,true));
});
