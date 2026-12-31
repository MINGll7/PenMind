import {useEffect,useState} from 'react'
import {api,day,message} from './api'
import {Modal} from './common'
import type {Page} from './types'
import {Markdown} from './ReaderText'
type Version={time:string;rev:number;actor:string}
export function PageContent({page}:{page:Page}){
 return <div className="history-page"><h3>{page.title}</h3>{page.blocks.map(b=><section key={b.id}>
  <b>{b.title}</b><Markdown value={b.body}/>{b.transcript&&<p className="hint">识别稿　{b.transcript}</p>}
  {b.annotations.map((n,i)=><p key={i}>{n.kind}　{n.text}</p>)}
  {b.personal&&<div className="call">我的补记　{b.personal}</div>}
  {b.tags.map(t=><span key={t}>#{t} </span>)}
 </section>)}{page.personal&&<div className="call">本页补记　{page.personal}</div>}</div>
}
export function History({page,close,restored}:{page:Page;close:()=>void;restored:(p:Page)=>void}){
 const [versions,set]=useState<Version[]>([]),[old,show]=useState<Page>(page),[err,say]=useState('')
 useEffect(()=>{api<Version[]>('/history/'+page.id).then(set).catch(e=>say(message(e)))},[page.id])
 async function restore(){
   if(!confirm('将第 '+old.rev+' 版恢复为最新版本？操作会保留当前版的历史。'))return
   try{restored(await api<Page>('/restore-page',{id:page.id,rev:page.rev,oldRev:old.rev}))}catch(e){say(message(e))}
 }
 return <Modal title="本页修改历史" close={close} width={930} actions={<><span className="footmsg">{err||'恢复会产生一个新版本，原始笔迹保持不变。'}</span>
    <button className="btn primary" disabled={old.rev===page.rev} onClick={restore}>恢复选中版本</button></>}>
   <div className="history"><nav>{versions.map(v=><button className={old.rev===v.rev?'chosen':''} key={v.rev} onClick={()=>api<Page>('/history/'+page.id+'/'+v.rev).then(show).catch(e=>say(message(e)))}>
    <b>第 {v.rev} 版 · {v.actor==='user'?'我的修改':v.actor}</b><small>{day(v.time)}</small></button>)}</nav>
    <PageContent page={old}/></div>
 </Modal>
}
