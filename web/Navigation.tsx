import {useEffect,useRef,useState} from 'react'
import {ArrowUpRight, BookOpen, ChevronRight, Ellipsis, Folder, FolderOpen, FolderPlus, ListChecks, Plus, Search, Settings2, Trash2, Upload, X, Network, MessagesSquare, BookOpenCheck} from 'lucide-react'
import type {Book, Library, Page, Hit} from './types'
import type {NodeInfo} from './common'
import {Cats, kindText, Modal} from './common'
import {highlight} from './ReaderText'
import {api, message, pad} from './api'
import {exportBook} from './downloads'
import {directoryText} from './directory'
import './about.css'

type Side={
 tree:Library;page:Page|null;book?:Book;cat:string;selectCat:(id:string)=>void
 open:(id:string,bid?:string)=>void;panel:(v:string)=>void;edit:(item:NodeInfo)=>void
 query:string;setQuery:(s:string)=>void;count:number
}
export function Sidebar({tree,page,book,cat,selectCat,open,panel,edit,query,setQuery,count}:Side){
 const [closed,toggle]=useState<string[]>(()=>JSON.parse(localStorage.getItem('penmind.closed')||'[]'))
 const [hits,set]=useState<Hit[]>([]),[scope,choose]=useState(''),[loading,wait]=useState(false)
 const selected=useRef<HTMLDivElement>(null)
 useEffect(()=>{localStorage.setItem('penmind.closed',JSON.stringify(closed))},[closed])
 useEffect(()=>{if(!book)return
   const ids=[book.id];let id=book.categoryId
   while(id){ids.push(id);id=tree.categories.find(c=>c.id===id)?.parentId||''}
   toggle(prev=>prev.filter(id=>!ids.includes(id)))
 },[book?.id,page?.id])
 useEffect(()=>{if(!query)requestAnimationFrame(()=>selected.current?.scrollIntoView({block:'nearest'}))},[page?.id,query])
 useEffect(()=>{
  if(!query.trim()){set([]);wait(false);return}
  wait(true)
  const ctrl=new AbortController(), t=setTimeout(()=>{
   api<Hit[]>('/search?'+new URLSearchParams({q:query,scope}),undefined,ctrl.signal)
     .then(res=>{if(!ctrl.signal.aborted){set(res);wait(false)}}).catch(()=>{if(!ctrl.signal.aborted){set([]);wait(false)}})
  },130)
  return ()=>{clearTimeout(t);ctrl.abort()}
 },[query,scope,tree])
 const expand=(id:string)=>toggle(v=>v.includes(id)?v.filter(item=>item!==id):[...v,id])
 const test=(c:NodeInfo,label=c.name)=><button className="more" aria-label={'管理'+label} onClick={()=>edit(c)}><Ellipsis size={16}/></button>
 function group(parent:string,depth=0):React.ReactNode{
   return <>
     {tree.categories.filter(c=>c.parentId===parent).map(c=>{
       const fold=closed.includes(c.id)
       return <div key={c.id}>
         <div className={'entry category'+(cat===c.id?' category-here':'')} style={{paddingLeft:depth*13}}>
           <button className="entry-label" onClick={()=>{selectCat(c.id);expand(c.id)}} title={c.name} aria-expanded={!fold}>
            <ChevronRight size={14} className={fold?'':'unfold'}/>{fold?<Folder size={16}/>:<FolderOpen size={16}/>}<span>{c.name}</span>
           </button>
           {test({...c,kind:'category'})}
         </div>
         {!fold&&group(c.id,depth+1)}
       </div>
     })}
     {tree.books.filter(b=>b.categoryId===parent).map(b=>{
       const fold=closed.includes(b.id)
       return <div key={b.id} className="booknode">
        <div className={'entry book'+(b.id===book?.id?' currentbook':'')} style={{paddingLeft:depth*10}}>
          <button className="entry-label" title={b.name} onClick={()=>{selectCat(parent);if(book?.id!==b.id&&b.pages.length){open(b.pages[0].id);toggle(v=>v.filter(k=>k!==b.id))}else expand(b.id)}} aria-expanded={!fold}>
            <ChevronRight size={14} className={fold?'':'unfold'}/><BookOpen size={15}/><span>{b.name}</span>
          </button>
          {test({name:b.name,id:b.id,kind:'book',parentId:b.categoryId})}
        </div>
        {!fold&&b.pages.map((p,i)=>{
          const {label,tooltip}=directoryText(p)
          return <div className={'entry directory'+(p.id===page?.id?' here':'')} ref={p.id===page?.id?selected:undefined} key={p.id} style={{paddingLeft:Math.min(depth,3)*8}}>
            <button className="entry-label" title={tooltip} onClick={()=>open(p.id)} aria-current={p.id===page?.id?'page':undefined}>
              <em>{pad(i+1)}</em><span>{label}</span>{p.draft&&<small>草稿</small>}
            </button>{test({name:p.title,id:p.id,kind:'page',parentId:b.id},tooltip)}
          </div>
        })}
         {!fold&&!b.pages.length&&<button className="link empty-folder" onClick={()=>edit({id:b.id,name:b.name,kind:'book',parentId:b.categoryId})}>空手记 · 追加手记</button>}
       </div>
     })}
   </>
 }
 return <aside className="rail">
  <header className="brand">
   <img src="/pen.svg" alt="" width={43} height={54}/>
   <div><b>笔记性</b><span>PENMIND</span></div>
   <button className="brand-help" aria-haspopup="dialog" onClick={()=>panel('about')}>产品说明</button>
  </header>
  <div className="rail-top">
   <div className="search"><Search size={16}/><input id="search" autoComplete="off" placeholder="搜索手记与批注" aria-label="搜索手记与批注" value={query} onChange={e=>setQuery(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&!e.nativeEvent.isComposing&&!loading&&hits[0]){open(hits[0].pageId,hits[0].blockId);e.currentTarget.blur()}}}/>
    {query?<button className="icon" onClick={()=>setQuery('')}><X size={15}/></button>:<kbd>/</kbd>}
   </div>
   <button className="topicbtn" onClick={()=>panel('topics')}>按主题串读 <ArrowUpRight size={16}/></button>
   <div className="learn-tools">
     <button title="知识图谱" onClick={()=>panel('graph')}><Network size={15}/>图谱</button>
     <button title="知识库问答与冲突核对" onClick={()=>panel('inquiry')}><MessagesSquare size={15}/>问答</button>
     <button title="复习题、间隔复习与薄弱点" onClick={()=>panel('study')}><BookOpenCheck size={15}/>复习</button>
   </div>
  </div>
  {query.trim()?<>
   <div className="scope"><span>{loading?'搜索中…':hits.length+' 条结果'}</span>
    <select aria-label="搜索范围" value={scope} onChange={e=>choose(e.target.value)}><option value="">全部手记</option>
      {cat&&<option value={cat}>当前分类</option>}{book&&<option value={book.id}>当前手记</option>}<option value="draft">仅草稿</option>
      {!['','draft',cat,book?.id].includes(scope)&&<option value={scope}>已选范围</option>}
    </select>
   </div>
   <nav className="lib-tree">{hits.map((h,i)=>{
     const b=tree.books.find(b=>b.pages.some(p=>p.id===h.pageId))
     const n=b?.pages.findIndex(p=>p.id===h.pageId)??-1
     return <button className="hit" key={i} onClick={()=>open(h.pageId,h.blockId)}>
       <small>{b?.name} · {pad(n+1)} 页 · {h.field}</small>
       <b>{highlight(h.label,query)}</b>
       <span>{highlight(h.snippet,query)}</span></button>})}
       {!hits.length&&!loading&&<p className="hint">没有找到相关段落。试试更短的词，或切换到草稿。</p>}
   </nav></>:<>
   <div className="treetop"><button onClick={()=>selectCat('')}>我的知识库</button><button className="icon" aria-label="新建分类" title="新建分类" onClick={()=>edit({create:true,id:'',kind:'category',name:'',parentId:cat})}><FolderPlus size={16}/></button></div>
   <nav className="lib-tree">{group('')}</nav>
  </>}
  <footer className="rail-foot">
    <button className="btn primary" onClick={()=>panel('upload')}><Upload size={15}/>上传手记</button>
    <div><button onClick={()=>panel('jobs')}><ListChecks size={15}/>任务{count>0&&<b>{count}</b>}</button><button onClick={()=>panel('trash')}><Trash2 size={14}/>回收站</button><button onClick={()=>panel('settings')}><Settings2 size={15}/>设置</button></div>
  </footer>
 </aside>
}

type ManageProps={tree:Library;item:NodeInfo;close:()=>void;done:(id:string,action:string,parent:string)=>void;upload:(category:string,target?:string)=>void;parse:(ids:string[])=>void}
export function Manage({tree,item,close,done,upload,parse}:ManageProps){
 const [name,set]=useState(item.create?'':item.name),[parent,move]=useState(item.parentId??'')
 const [err,say]=useState(''),[busy,wait]=useState(false),[keep,retain]=useState(true)
 const kind=item.kind
 const drafts=tree.books.find(b=>b.id===item.id)?.pages.filter(p=>p.draft).map(p=>p.id)??[]
 async function download(format:string){
   wait(true);say('正在准备手记…')
   try{await exportBook(item.id,item.name,format);say(format==='pdf'?'请在打印界面选择另存为 PDF。':'已生成文件。')}
   catch(e){say(message(e))}finally{wait(false)}
 }
 async function commit(action:string){
   if(action==='delete'&&!confirm('将「'+item.name+'」'+(kind==='category'&&!keep?'及其中全部内容':'')+'放入回收站？'))return
   wait(true)
   try{const {id}=await api<{id:string}>('/manage',{id:item.id,kind,action,name,parentId:parent,keepChildren:keep});done(id,action,parent)}
   catch(e){say(message(e));wait(false)}
 }
 return <Modal title={(item.create?'新建':'管理')+kindText[kind]} width={490} close={close} actions={<><span className="footmsg">{err}</span>
  <button className="btn" onClick={close}>取消</button>
  <button className="btn primary" disabled={busy||!name.trim()} onClick={()=>commit(item.create?'add':'rename')}>{item.create?'创建分类':'保存名称'}</button></>}>
   <label>名称<input autoFocus value={name} onChange={e=>set(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&!e.nativeEvent.isComposing)void commit(item.create?'add':'rename')}}/></label>
   <div className="inline"><label style={{flex:1}}>{kind==='page'?'所属手记':'上级目录'}<select value={parent} onChange={e=>move(e.target.value)}>
     {kind==='page'?tree.books.map(b=><option key={b.id} value={b.id}>{b.name}</option>):<Cats tree={tree} omit={item.id}/>}
    </select></label>{!item.create&&<button className="btn" disabled={busy||item.parentId===parent} onClick={()=>commit('move')}>移动到此处</button>}</div>
   {!item.create&&<>
   <div className="cmds"><button className="btn" disabled={busy} onClick={()=>commit('up')}>上移</button><button className="btn" disabled={busy} onClick={()=>commit('down')}>下移</button>
    {kind!=='page'&&<button className="btn" onClick={()=>upload(kind==='category'?item.id:item.parentId||'',kind==='book'?item.id:undefined)}><Plus size={15}/>{kind==='book'?'追加手记':'上传到此分类'}</button>}</div>
   {kind==='book'&&<>
     {!!drafts.length&&<button className="link" style={{marginTop:12}} disabled={busy} onClick={()=>parse(drafts)}>选择草稿批量解析 · {drafts.length} 页</button>}
     <hr/><h3>导出整份手记</h3><p className="hint">包含原稿、批注、个人补记和未入库草稿。PDF 通过浏览器打印保存。</p>
     <div className="cmds">{['markdown','html','pdf'].map((v,i)=><button key={v} className="btn" disabled={busy} onClick={()=>download(v)}>{['Markdown + 附图','独立 HTML','打印 / PDF'][i]}</button>)}</div></>}
   <hr/>
   {kind==='category'&&<label className="tick"><input type="checkbox" checked={keep} onChange={()=>retain(!keep)}/>删除分类时保留其中内容，移到上一级</label>}
   <button className="danger" disabled={busy} onClick={()=>commit('delete')}>移入回收站</button>
   </>}
  </Modal>
}
