export async function api<T=void>(path:string,body?:unknown,signal?:AbortSignal):Promise<T>{
  const form=body instanceof FormData
  const res=await fetch('/api'+path,{
    method:body===undefined?'GET':'POST',signal,
    headers:{'X-PenMind':'desktop',...((form||body===undefined)?{}:{'Content-Type':'application/json'})},
    body:form?body:JSON.stringify(body)
  }).catch(e=>{if(e.name==='AbortError')throw e;throw new Error('无法连接本地服务，请重新启动笔记性')})
  const result=await res.json().catch(()=>null)
  if(!res.ok)throw Object.assign(new Error(result?.detail||'本机读写失败，请检查空间后重试'),{status:res.status})
  return result as T
}
export const message=(err:unknown)=>err instanceof Error?err.message:'操作失败'
export const day=(iso:string)=>new Date(iso).toLocaleString('zh-CN',{hour12:false})
export const pad=(n:number)=>String(n).padStart(2,'0')
