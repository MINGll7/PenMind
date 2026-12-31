import {useEffect,useState} from 'react'
import {BookOpen,FileText,Folder,RotateCcw,Trash2,TriangleAlert} from 'lucide-react'
import {api,day,message} from './api'
import {Modal,kindText,type NodeInfo} from './common'
import './trash.css'

type Entry = NodeInfo & {removedAt:string; parentName:string|null; pages:number}
type Summary = {token:string;categories:number;books:number;pages:number;revisions:number;cards:number;jobs:number;files:number;retained:number}
type Plan = Summary & {all:boolean;ids:string[];name:string}
const icons={category:Folder,book:BookOpen,page:FileText}

export default function Trash({close,changed}:{close:()=>void;changed:()=>void}){
  const [items,set]=useState<Entry[]>([]),[err,say]=useState(''),[note,notify]=useState('')
  const [busy,wait]=useState(true),[plan,review]=useState<Plan>()
  async function reload(){
    set(await api<Entry[]>('/trash'))
  }
  useEffect(()=>{reload().catch(e=>say(message(e))).finally(()=>wait(false))},[])
  async function run(action:()=>Promise<void>){
    if(busy)return
    wait(true);say('');notify('')
    try{await action()}
    catch(e){
      review(undefined);say(message(e))
      try{await reload()}catch{set([])}
    }finally{wait(false)}
  }
  function restore(n:Entry){
    void run(async()=>{
      await api('/manage',{action:'restore',id:n.id,kind:n.kind})
      set(items.filter(x=>x.id!==n.id))
      notify('已恢复「'+n.name+'」')
      changed()
    })
  }
  function preview(n?:Entry){
    void run(async()=>{
      const request={all:!n,ids:n?[n.id]:items.map(row=>row.id)}
      const details=await api<Summary>('/trash/preview',request)
      review({...request,...details,name:n?'「'+n.name+'」':'回收站中的全部 '+items.length+' 项'})
    })
  }
  function erase(p:Plan){
    void run(async()=>{
      const result=await api<{failedFiles:number}>('/trash/purge',{
        ids:p.ids,all:p.all,token:p.token,confirmed:true
      })
      review(undefined)
      set(items.filter(n=>!p.ids.includes(n.id)))
      notify((p.all?'已清空回收站':'已永久删除'+p.name)+
        (result.failedFiles?'。有 '+result.failedFiles+' 个附件暂未能从磁盘移除。':''))
      changed()
    })
  }
  if(plan){
    const counts=[
      [plan.categories,' 个分类'],[plan.books,' 本手记'],[plan.pages,' 页'],
      [plan.revisions,' 个历史版本'],[plan.cards,' 张复习卡'],[plan.jobs,' 条解析任务']
    ].filter(([n])=>n).map(([n,unit])=>String(n)+unit).join('、')
    return <Modal key="confirm" title={plan.all?'清空回收站？':'永久删除？'} width={550}
      close={()=>{if(!busy)review(undefined)}} actions={<>
       <button className="btn" autoFocus disabled={busy} onClick={()=>review(undefined)}>取消</button>
       <button className="btn trash-confirm" disabled={busy} onClick={()=>erase(plan)}>
         <Trash2 size={15}/>{busy?'删除中…':plan.all?'确认清空':'确认永久删除'}
       </button>
      </>}>
      <div className="trash-warning"><TriangleAlert size={19}/><strong>将从当前知识库永久删除{plan.name}，无法从回收站恢复。</strong></div>
      <p>涉及 {counts}。{plan.pages>0&&'相关链接和主题引用会一并移除。'}</p>
      <p className="hint">{!!plan.files&&<>将清理 {plan.files} 个不再使用的本机附件。</>}
        {!!plan.retained&&<>其他页面或恢复点仍需使用的 {plan.retained} 个附件会保留。</>}
        原来选择上传的文件、已有备份和恢复点不受影响。</p>
    </Modal>
  }
  return <Modal key="list" title="回收站" close={()=>{if(!busy)close()}} width={735} actions={<>
    <span className="footmsg" role="status">{err?<span className="danger">{err}</span>:note||(busy?'正在读取…':'共 '+items.length+' 项')}</span>
    {err&&<button className="btn" disabled={busy} onClick={()=>run(reload)}>刷新</button>}
    {!!items.length&&<button className="btn trash-clear" disabled={busy} onClick={()=>preview()}><Trash2 size={15}/>清空回收站</button>}
    <button className="btn" onClick={close} disabled={busy}>关闭</button>
  </>}>
    {!!items.length&&<div className="hint">恢复后可在目录中重新打开。永久删除会同时移除该条目的历史版本。</div>}
    {items.map(n=>{
      const Icon=icons[n.kind]
      return <div key={n.id} className="listline trash-row">
        <Icon size={18} aria-hidden="true"/>
        <div><b>{n.name}</b>
          <div className="hint">{kindText[n.kind]}{n.kind!=='page'&&' · '+n.pages+' 页'}　{n.parentName||'我的知识库'}　{day(n.removedAt)}</div>
        </div>
        <button className="btn" disabled={busy} onClick={()=>restore(n)}><RotateCcw size={14}/>恢复</button>
        <button className="trash-remove" disabled={busy} onClick={()=>preview(n)}>永久删除</button>
      </div>
    })}
    {!items.length&&!err&&!busy&&<div className="trash-empty"><Trash2 size={28} strokeWidth={1.5}/><b>回收站是空的</b>
      <span className="hint">移入回收站的分类、手记和页面会显示在这里。</span></div>}
  </Modal>
}
