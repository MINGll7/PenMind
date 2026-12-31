import {useEffect,useState} from 'react'
import type {Link,Library,Page,Topic} from './types'
import {ArrowUp,ArrowDown,X,Plus,Settings2,Link2} from 'lucide-react'
import {api,message} from './api'
import {Modal} from './common'
type Edge=Link & {edge:string;note:string;localBlock:string;reverse:boolean}
type Props={page:Page|null;selected:string;tree:Library;close:()=>void;go:(pid:string,bid:string)=>void;read:(steps:Link[],idx:number,name:string)=>void;changed:()=>Promise<void>;links:boolean}
export default function Links({page,selected,tree,close,go,read,changed,links}:Props){
 const [pair,tab]=useState(links),[manage,choose]=useState<number>()
 const [from,source]=useState(selected),[to,book]=useState(page?.bookId||''),[dest,target]=useState(''),[bid,point]=useState('')
 const [edges,list]=useState<Edge[]>([]),[other,show]=useState<Page>()
 const [note,annotate]=useState(''),[err,say]=useState(''),[busy,wait]=useState(false)
 const p=tree.books.find(b=>b.id===to)?.pages.filter(p=>!p.draft&&p.id!==page?.id)||[]
 const chosen=page?.blocks.find(b=>b.id===from)
 const action=async(task:()=>Promise<unknown>)=>{
   if(busy)return
   wait(true);say('')
   try{await task()}catch(e){say(message(e))}finally{wait(false)}
 }
 useEffect(()=>{if(page)api<Edge[]>('/links/'+page.id).then(list).catch(e=>say(message(e)))},[page?.id])
 useEffect(()=>{let clean=false;show(undefined)
   if(dest)api<Page>('/page/'+dest).then(v=>{if(!clean)show(v)}).catch(e=>say(message(e)))
   return ()=>{clean=true}
 },[dest])
 function connect(remove?:string){
   void action(async()=>{
     list(await api<Edge[]>('/links',{pageId:page!.id,blockId:from,target:dest,targetBlock:bid,note,remove}))
     annotate('');say(remove?'已解除双向关联':'两个页面现在都能看到这条关联')
   })
 }
 function topic(cmd:string,t?:Topic,l?:Link){
   let name:string|undefined, intro:string|undefined
   if(cmd==='delete'&&!confirm('仅删除主题和串读顺序，保留原有笔记。确定继续？'))return
   if(cmd==='new'||cmd==='rename'){
     name=prompt('主题名称',t?.name||'')?.trim()
     if(!name)return
     intro=prompt('主题说明（可留空）',t?.intro||'')??t?.intro??''
   }
   void action(async()=>{
     await api('/topics',{action:cmd,topicId:t?.id,pageId:l?.pageId||page?.id,blockId:l?.blockId||from,name,intro})
     await changed()
     if(cmd==='new'||cmd==='add')say('已加入主题，原稿顺序保持不变。')
   })
 }
 return <Modal title={pair?'双向关联':'按主题串读'} close={close} width={810} actions={<><span className="footmsg">{err}</span><button className="btn" onClick={close}>关闭</button></>}>
   <div className="tabs"><button onClick={()=>tab(false)} className={!pair?'current':''}>主题串读</button>
    <button disabled={!page} className={pair?'current':''} onClick={()=>tab(true)}>双向关联{edges.length?' · '+edges.length:''}</button></div>
   {page&&page.draft?<p className="hint">当前页尚未入库，确认入库后可建立关联。</p>:page&&<div className="inline">
    <label style={{flex:1,minWidth:0}}>当前位置<select value={from} onChange={e=>source(e.target.value)}><option value="">{page.nav} · 整页</option>
     {page.blocks.map((b,i)=><option key={b.id} value={b.id}>{i+1}　{b.title||'未题段落'}</option>)}</select></label>
    {!pair&&<button className="btn" disabled={busy||!chosen} title="选择段落后可创建主题" onClick={()=>topic('new')}><Plus size={14}/>新建主题</button>}
   </div>}
   {!pair?<>{!chosen&&<p className="hint">按顺序点选阅读，或在上方选择段落加入主题。</p>}
     {tree.topics.map(t=><div className="topicline" key={t.id}>
       <div className="split"><h3>{t.name}</h3><div className="cmds">
        {chosen&&!page?.draft&&<button disabled={busy||t.items.some(i=>i.pageId===page?.id&&i.blockId===from)} onClick={()=>topic('add',t)}>＋ 加入当前段</button>}
        <button title="管理主题" aria-label={'管理主题 '+t.name} onClick={()=>choose(manage===t.id?undefined:t.id)}><Settings2 size={14}/> 管理</button></div></div>
       {t.intro&&<p>{t.intro}</p>}
       {t.items.map((l,i)=>manage===t.id?<div className="listline" key={i}><span>{l.label}</span>
        <div className="cmds"><button title="上移" disabled={busy||i===0} onClick={()=>topic('up',t,l)}><ArrowUp size={15}/></button>
        <button title="下移" disabled={busy||i===t.items.length-1} onClick={()=>topic('down',t,l)}><ArrowDown size={15}/></button>
        <button title="移出主题" disabled={busy} onClick={()=>topic('remove',t,l)}><X size={15}/></button></div></div>:
         <button key={i} onClick={()=>read(t.items,i,t.name)}>{l.label}</button>)}
       {manage===t.id&&<><button onClick={()=>topic('rename',t)}>修改名称和说明</button><button onClick={()=>topic('delete',t)}>删除主题</button></>}
     </div>)}
   </>:page&&<>
    {!page.draft&&<>
     <div className="grid2"><label>目标手记<select value={to} onChange={e=>{book(e.target.value);target('');point('')}}>
        {tree.books.map(b=><option key={b.id} value={b.id}>{b.name}</option>)}</select></label>
     <label>目标页<select value={dest} onChange={e=>{target(e.target.value);point('')}}><option value="">选择已入库的另一页</option>{p.map(s=><option value={s.id} key={s.id}>{s.title}</option>)}</select></label></div>
     {other&&<label>目标段落<select value={bid} onChange={e=>point(e.target.value)}><option value="">整页</option>
      {other.blocks.map((b,i)=><option key={b.id} value={b.id}>{i+1}　{b.title}</option>)}</select></label>}
     <div className="inline"><label style={{flex:1}}>关联说明<input value={note} maxLength={400} placeholder="例如，这里有对比实验" onChange={e=>annotate(e.target.value)}/></label>
      <button className="btn primary" disabled={!dest||!other||busy} onClick={()=>connect()}><Link2 size={15}/>建立双向关联</button></div>
    </>}
    <h3>本页的关联</h3>
    {!edges.length&&<p className="hint">建立后可从任一端跳转到对方的原稿和段落。</p>}
    {edges.map(l=><div className="listline" key={l.edge}><div><small>{l.reverse?'反向引用':'关联'} · {l.localBlock?page.blocks.find(b=>b.id===l.localBlock)?.title||'原段落已移除':'整页'}</small><div>
     <button className="link" disabled={!l.pageId} onClick={()=>go(l.pageId,l.blockId)}>{l.label}</button></div>{l.note}</div>
      <button className="btn" disabled={busy} onClick={()=>{if(confirm('确定解除这条双向关联？'))connect(l.edge)}}>解除</button></div>)}
   </>}
 </Modal>
}
