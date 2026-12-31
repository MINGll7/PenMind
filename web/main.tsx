import {lazy,Suspense,useEffect,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {BookOpen,ChevronLeft,ChevronRight,PanelLeft,X,CircleCheck} from 'lucide-react'
import {api,message} from './api'
import {Modal,blank,type Job,type NodeInfo,type Send} from './common'
import type {Library,Page,Link,Box,Candidate} from './types'
import {useDraft} from './state'
import {Sidebar,Manage} from './Navigation'
import {History,PageContent} from './More'
import Trash from './Trash'
import About from './About'
import Links from './Links'
import {Upload,Consent,Tasks} from './Import'
import Settings from './Settings'
import Reader from './Reader'
import './app.css'

const Graph=lazy(()=>import('./Graph'))
const Study=lazy(()=>import('./Study'))
const Inquiry=lazy(()=>import('./Inquiry'))
const Diff=lazy(()=>import('./ReaderDiff'))

type Route={name:string;items:Link[];idx:number}
type Review={id:string;candidate:Candidate;baseline?:Candidate;box?:Box}
function App(){
 const [tree,setTree]=useState<Library>(blank),[ready,start]=useState(false)
 const [cat,category]=useState(''),[target,bookTarget]=useState<string>()
 const [selected,pick]=useState(''),[query,search]=useState(''),[route,path]=useState<Route>()
 const [side,show]=useState(true),[panel,modal]=useState(''),[item,node]=useState<NodeInfo>()
 const [alert,notice]=useState(''),[jobs,tasks]=useState<Job[]>([]),[send,plan]=useState<Send>()
 const [review,diff]=useState<Review>()
 const [published,success]=useState<{count:number}>()
 useEffect(()=>{
   if(!published)return
   const timer=setTimeout(()=>success(undefined),5500)
   return ()=>clearTimeout(timer)
 },[published])
 const request=useRef(0),lastJobs=useRef<Job[]>([])
 const draft=useDraft(saved=>setTree(old=>({...old,books:old.books.map(b=>b.id!==saved.bookId?b:{...b,pages:b.pages.map(p=>p.id!==saved.id?p:{...p,title:saved.title,nav:saved.nav,draft:saved.draft})})})))
 const {page,save,reset}=draft
 const book=tree.books.find(b=>b.id===page?.bookId)
 const count=jobs.filter(j=>['running','queued','review','failed','unknown'].includes(j.status)).length
 const fail=(e:unknown)=>notice(message(e))
 function close(){modal('');bookTarget(undefined)}
 function position(pid:string,bid='',push=false){
    pick(bid)
    const hash='#'+pid+(bid?'/'+bid:'')
    if(location.hash!==hash){if(push)history.pushState(null,'',hash);else history.replaceState(null,'',hash)}
    localStorage.setItem('penmind.last',hash)
 }
 function address(){
   const raw=(location.hash||localStorage.getItem('penmind.last')||'').slice(1)
   if(/^p\d+-\d+$/.test(raw))return [raw.split('-')[0],raw]
   return raw.split('/')
 }
 async function load(id:string,bid='',push=true,chain?:Route){
   const req=++request.current
   if(!await save()||request.current!==req)return false
   try{
     const p=await api<Page>('/page/'+encodeURIComponent(id))
     if(request.current!==req||draft.dirty.current)return false
     const valid=bid&&p.blocks.some(b=>b.id===bid)
     reset(p);position(id,valid?bid:'',push);path(chain);close()
     const dest=tree.books.find(b=>b.id===p.bookId)
     if(dest)category(dest.categoryId)
     if(bid&&!valid)notice('该段已移除，已打开原页。可在历史版本中查看。')
     if(valid&&bid===selected&&page?.id===id)document.querySelector('[data-pmr-id="'+CSS.escape(bid)+'"]')?.scrollIntoView({block:'center'})
     return true
   }catch(e){fail(e);return false}
 }
 async function refresh(focus?:string,force=false){
   const t=await api<Library>('/tree')
   setTree(t)
   const p=draft.current.current
   const all=t.books.flatMap(b=>b.pages)
   const [lastId,lastBlock]=address()
   const pid=focus||p?.id||lastId
   const chosen=all.find(v=>v.id===pid)||all[0]
   if(!chosen){reset(null);start(true);return}
   if(force||p?.id!==chosen.id){
     await load(chosen.id,chosen.id===lastId?lastBlock:'',!!focus)
     category(t.books.find(b=>b.pages.some(v=>v.id===chosen.id))?.categoryId||'')
   }
   start(true)
 }
 function updateJobs(rows:Job[]){
    const done=rows.filter(j=>j.status==='done'&&!lastJobs.current.some(v=>v.id===j.id&&v.status==='done'))
    const first=!lastJobs.current.length
    lastJobs.current=rows;tasks(rows)
    if(done.length&&(!first||draft.current.current)){
       api<Library>('/tree').then(setTree).catch(fail)
       const p=draft.current.current
       if(p?.draft&&!p.blocks.length&&done.some(j=>j.pageId===p.id)){
          api<Page>('/page/'+p.id).then(latest=>{
             if(draft.current.current===p&&!draft.dirty.current&&latest.rev>p.rev)reset(latest)
          }).catch(fail)
       }
    }
 }
 const poll=()=>api<Job[]>('/jobs').then(updateJobs).catch(fail)
 useEffect(()=>{
   void refresh().catch(fail)
   const source=new EventSource('/api/events')
   source.onmessage=e=>updateJobs(JSON.parse(e.data))
   const reconnect=setInterval(()=>{if(source.readyState!==EventSource.OPEN)void poll()},7000)
   return ()=>{source.close();clearInterval(reconnect)}
 },[])
 useEffect(()=>{
   function key(e:KeyboardEvent){
     if(e.defaultPrevented||document.querySelector('dialog[open], [aria-modal=true]')||e.isComposing)return
     if(e.key==='Escape'&&(e.target as HTMLElement).id==='search'){search('');document.getElementById('search')?.blur();return}
     if((e.target as HTMLElement).closest('input,select,textarea,[contenteditable]'))return
     if(e.key==='/'&&!e.ctrlKey&&!e.metaKey){e.preventDefault();show(true);requestAnimationFrame(()=>document.getElementById('search')?.focus())}
     if(e.key==='Escape'){search('');if(page)position(page.id)}
   }
   function back(){const [id,bid]=address();if(id)void load(id,bid,false)}
   window.addEventListener('keydown',key);window.addEventListener('popstate',back)
   return ()=>{window.removeEventListener('keydown',key);window.removeEventListener('popstate',back)}
 })
 async function open(name:string){
   if(!await save())return
   if(['topics','links','graph','inquiry','study'].includes(name)){
     try{setTree(await api<Library>('/tree'))}catch(e){fail(e);return}
   }
   modal(name)
 }
 function prepare(s:Send){plan(s);void open('send')}
 function goto(id:string,bid?:string){void load(id,bid)}
 function follow(items:Link[],idx:number,name:string){const step=items[idx];if(step)void load(step.pageId,step.blockId,true,{items,idx,name})}
 async function openReview(j:Job){
   try{if(!await load(j.pageId))return;const r=await api<Review>('/review/'+j.id);diff({...r,id:j.id});modal('review')}catch(e){fail(e)}
 }
 async function apply(p:Page,baseline?:Candidate){
    try{const updated=await api<Page>('/review/'+review!.id,{page:p,baseline});reset(updated);close();await refresh();await poll()}catch(e){close();fail(e)}
 }
 async function publish(){
   if(!await save())return
   const current=draft.current.current
   if(!current?.draft||current.id!==page?.id)return
   const pending=current.blocks.filter(b=>b.warnings?.length||!b.regions.length).length
   const warning=!current.blocks.length?'本页还没有文字段落。现在入库会保留原稿，手写内容需要解析或录入后才能搜到。':
     pending?'还有 '+pending+' 段待核对或定位。入库后这些提示会保留，可以继续修订。':''
   if(warning&&!confirm(warning+'\n\n仍要将本页加入知识库吗？'))return
   try{
     const updated=await api<Page>('/save',{...current,draft:false})
     if(draft.current.current===current)reset(updated)
     else if(draft.current.current?.id===current.id&&draft.dirty.current){
        const local=draft.current.current
        reset(updated);draft.edit({...local,draft:false})
     }
     success({count:1})
     await refresh()
   }catch(e){fail(e)}
 }
 async function managed(id:string,action:string,parent:string){
    close()
    try{
      await refresh(undefined,['move','rename','delete'].includes(action))
      if(item?.kind==='category'){category(action==='delete'?item.parentId||'':id)}
      if(item?.kind==='book'&&action==='move')category(parent)
    }catch(e){fail(e)}
 }
 const problems=draft.error||alert
 return <div className="app">
   {side&&<Sidebar tree={tree} page={page} book={book} cat={cat} selectCat={category} open={goto} panel={open}
     query={query} setQuery={search} count={count} edit={n=>{node(n);void open('manage')}}/>}
   <div className="desktop">
    {published&&<div className="publish-done" role="status"><CircleCheck size={17}/>
      {published.count===1?'本页已入库':published.count+' 页已入库'}，可在「全部手记」中搜索。后续修改仍会自动保存。
      <button className="icon" aria-label="关闭入库提示" onClick={()=>success(undefined)}><X size={15}/></button>
    </div>}
    {route&&<div className="route"><BookOpen size={16}/><b>{route.name}</b><span>{route.idx+1} / {route.items.length}</span>
     <button disabled={!route.idx} onClick={()=>follow(route.items,route.idx-1,route.name)}><ChevronLeft size={16}/>上一段</button>
     <button disabled={route.idx===route.items.length-1} onClick={()=>follow(route.items,route.idx+1,route.name)}>下一段<ChevronRight size={16}/></button>
     <button onClick={()=>path(undefined)}>返回原页顺序 <X size={15}/></button></div>}
    {problems&&<div className="problem" role="alert">{problems}
       {draft.error&&<button onClick={()=>void save()}>重试保存</button>}
       {draft.error&&page&&<button onClick={()=>navigator.clipboard.writeText(JSON.stringify(page,null,2))}>复制当前内容</button>}
       {!draft.error&&<button onClick={()=>notice('')}><X size={16}/></button>}</div>}
    {page&&book?<Reader page={page} book={book} selected={selected} query={query} saveStatus={draft.status}
       onSelect={id=>position(page.id,id)} onChange={draft.edit} onFlush={()=>void save()} onGo={goto}
       onLinks={()=>void open('links')} onHistory={()=>void open('history')} onParse={box=>prepare({ids:[page.id],box})} onPublish={publish} onToggleNav={()=>show(v=>!v)}/>:
      <div className="about landing"><img src="/pen.svg" width="72"/><h1>笔记性</h1>
       <p>{ready?'把你的笔记，变成你的记性。':'正在打开本地知识库…'}</p>
       <div className="cmds">{ready&&<button className="btn primary" onClick={()=>open('upload')}>上传第一份手记</button>}
       {!side&&<button className="btn" onClick={()=>show(true)}><PanelLeft size={15}/>打开目录</button>}</div></div>}
   </div>
   {(panel==='topics'||panel==='links')&&<Links tree={tree} page={page} selected={selected} close={close} read={follow} go={goto} links={panel==='links'} changed={()=>refresh()}/>}
   <Suspense fallback={<span role="status">正在打开…</span>}>
   {panel==='graph'&&<Graph tree={tree} page={page} close={close} go={goto}/>}
   {panel==='inquiry'&&<Inquiry tree={tree} page={page} close={close} go={goto}/>}
   {panel==='study'&&<Study tree={tree} page={page} selected={selected} close={close} go={goto}/>}
   {panel==='about'&&<About close={close}/>}
   {panel==='trash'&&<Trash close={close} changed={()=>{
     void refresh().catch(fail)
     void poll()
   }}/>}
   {panel==='manage'&&item&&<Manage item={item} tree={tree} close={close} upload={(c,b)=>{category(c);bookTarget(b);modal('upload')}} parse={ids=>prepare({ids})} done={managed}/>}
   {panel==='history'&&page&&<History page={page} close={close} restored={p=>{reset(p);close();refresh().catch(fail)}}/>}
   {panel==='upload'&&<Upload tree={tree} cat={cat} target={target} close={close} done={async(ids,external)=>{
     close();search('');await refresh(ids[0],true);if(external)prepare({ids})
   }}/>}
   {panel==='send'&&send&&<Consent tree={tree} send={send} settings={picked=>{plan({...send,picked});modal('settingsBack')}} close={close} done={()=>{modal('jobs');void poll()}}/>}
   {panel==='jobs'&&<Tasks jobs={jobs} tree={tree} close={close} open={goto} send={prepare} refresh={poll} review={openReview} changed={count=>{success({count});close();void refresh(undefined,true).catch(fail)}}/>}
   {panel==='review'&&review&&page&&<Diff page={page} candidate={review.candidate} baseline={review.baseline??undefined} box={review.box} onApply={apply} onClose={()=>modal('jobs')}/>}
   </Suspense>
   {panel.startsWith('settings')&&<Settings tree={tree} close={()=>panel==='settingsBack'?modal('send'):close()}/>}
   {draft.conflict&&page&&<Modal title="此页在其他窗口有新修改" width={920} close={()=>draft.compare(undefined)} actions={<>
      <button className="btn" onClick={()=>navigator.clipboard.writeText(JSON.stringify(page,null,2))}>复制我的版本</button>
      <button className="btn" onClick={()=>draft.reset(draft.conflict!)}>载入本机最新版</button>
      <button className="btn primary" onClick={()=>{const v=draft.conflict!;if(confirm('用当前窗口的整页替换最新内容？最新内容保留在历史中。')){draft.reset(v);draft.edit(page);void save()}}}>明确采用我的版本</button></>}>
     <div className="grid2"><div><b>当前窗口</b><PageContent page={page}/></div><div><b>本机最新版</b><PageContent page={draft.conflict}/></div></div></Modal>}
 </div>
}
createRoot(document.getElementById('root')!).render(<App/>)
