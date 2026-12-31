import {api} from './api'
async function download(path:string,body:object={}){
  const res=await fetch('/api/'+path,{method:'POST',headers:{'X-PenMind':'desktop','Content-Type':'application/json'},body:JSON.stringify(body)})
  if(!res.ok)throw Error((await res.json().catch(()=>null))?.detail||'文件生成失败，请检查存储空间')
  return res
}
function save(blob:Blob,filename:string){
 const link=document.createElement('a')
 link.href=URL.createObjectURL(blob)
 link.download=filename.replace(/[<>:"/\\|?*\x00-\x1F]/g,'-')
 document.body.append(link)
 link.click();link.remove()
 setTimeout(()=>URL.revokeObjectURL(link.href),60_000)
}
export async function exportBook(bookId:string,name:string,format:string){
 const res=await download('export',{bookId,format:format==='pdf'?'html':format})
 if(format!=='pdf'){
   save(await res.blob(), name+(format==='html'?'.html':'.zip'))
   return
 }
 // Print in a scriptless local frame, preserving embedded page images and original source references.
 const doc=new DOMParser().parseFromString(await res.text(),'text/html')
 doc.querySelectorAll('script,meta[http-equiv],aside').forEach(el=>el.remove())
 doc.querySelectorAll('details').forEach(el=>el.setAttribute('open',''))
 const frame=document.createElement('iframe')
 frame.title='打印手记'
 frame.style.cssText='position:fixed;left:-10000px;width:1400px;height:900px;border:0'
 const ready=new Promise<void>((resolve,reject)=>{
   frame.onload=()=>resolve()
   frame.onerror=()=>reject(Error('无法创建打印预览'))
 })
 frame.srcdoc='<!doctype html>'+doc.documentElement.outerHTML
 document.body.append(frame)
 try{
   await ready
   const win=frame.contentWindow!
   await Promise.all(Array.from(win.document.images).map(i=>i.decode()))
   const title=document.title
   document.title=name
   try{win.focus();win.print()}finally{document.title=title}
 }finally{setTimeout(()=>frame.remove(),1500)}
}
export async function backup(){
 const response=await download('backup')
 const name=response.headers.get('content-disposition')?.match(/PenMind-[0-9a-f]{64}\.zip/)?.[0]
 if(!name)throw Error('未能取得备份摘要')
 save(await response.blob(),name)
 return name.slice(8,-4)
}
export async function restore(file:File,digest:string){
 const form=new FormData();form.append('file',file)
 await api('/import-backup?digest='+encodeURIComponent(digest.trim()),form)
 location.replace(location.pathname)
 location.reload()
}
