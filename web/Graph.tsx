import {useEffect,useMemo,useState} from 'react'
import {ArrowLeft,ArrowUpRight,BookOpen,ChevronLeft,ChevronRight,FileText,Hash,Layers,LocateFixed,Network,Search,TextQuote} from 'lucide-react'
import {Modal} from './common'
import {api,message,pad} from './api'
import type {Library,Page} from './types'
import './graph.css'

type Props={tree:Library;page:Page|null;close:()=>void;go:(pid:string,bid:string)=>void}
const typeLabel={topic:'主题',book:'手记',page:'页',block:'段落',tag:'标签'}
const icon={topic:Layers,book:BookOpen,page:FileText,block:TextQuote,tag:Hash}
type Kind=keyof typeof typeLabel
type Node={
  kind:Kind;title:string;nav?:string;excerpt?:string;bookId?:string;pageId?:string;
  blockId?:string;pageNo?:number;blockNo?:number;located?:boolean
}
const relations={manual:'双向关联',route:'主题串读',continuation:'跨页接续',reference:'关联手记',tag:'标签',contains:'手记目录'}
type Relation=keyof typeof relations
type Edge={source:number;target:number;kind:Relation;order?:number;note?:string}
type Data={nodes:Node[];edges:Edge[]}
type Step={id:number;offset:number;filter:Relation|''}
type Entry={node:Node;id:number;connections:Edge[]}
const batch=8
const fold=(s:string)=>s.normalize('NFKC').toLowerCase().replace(/\s+/g,'')
const counts=(n:Node)=>n.blockNo?pad(n.pageNo!)+'.'+pad(n.blockNo):n.pageNo?'第 '+pad(n.pageNo)+' 页':''

function describe(e:Edge,from:number,n:Node){
  const out=e.source===from
  switch(e.kind){
    case 'manual':return '双向关联'
    case 'route':return out?'串读 '+pad(e.order!):'所属主题'
    case 'tag':return out?'标记段落':'段落标签'
    case 'continuation':return out?e.note||'接续':e.note==='接上页'?'后续页':'前一页'
    case 'reference':return out?'关联手记':'引用此段'
    case 'contains':return (out?'包含':'所属')+typeLabel[n.kind]
  }
}

function Explorer({data,tree,page,go}:{data:Data}&Omit<Props,'close'>){
  const {nodes,edges}=data
  const {entries,byType,bookNames}=useMemo(()=>{
    const list:Entry[]=nodes.map((node,id)=>({node,id,connections:[]}))
    const types:Record<Kind,Entry[]>={topic:[],book:[],page:[],block:[],tag:[]}
    const names=new Map(tree.books.map(b=>[b.id,b.name]))
    for(const e of list){
      types[e.node.kind].push(e)
      if(e.node.kind==='book')names.set(e.node.bookId!,e.node.title)
    }
    for(const e of edges){
      list[e.source].connections.push(e)
      list[e.target].connections.push(e)
    }
    return {entries:list,byType:types,bookNames:names}
  },[nodes,edges,tree.books])
  const home=byType.page.find(e=>e.node.pageId===page?.id)
  const initial=home||byType.topic[0]||byType.book[0]
  const [trail,setTrail]=useState<Step[]>(()=>[{id:initial.id,offset:0,filter:''}])
  const [tab,setTab]=useState<Kind>(byType.topic.length?'topic':'book')
  const [query,search]=useState('')
  const [limit,more]=useState(60)
  const [hover,inspect]=useState<number>()
  const step=trail[trail.length-1]
  const focus=entries[step.id]
  const center=focus.node,CenterIcon=icon[center.kind]
  const key=fold(query)
  const result=useMemo(()=>key?entries.filter(({node:n})=>
    fold(n.title+' '+(n.nav||'')+' '+(n.excerpt||'')).includes(key)):byType[tab],[entries,key,tab,byType])
  const options=(Object.keys(relations) as Relation[]).filter(kind=>focus.connections.some(e=>e.kind===kind))
  const adjacent=useMemo(()=>{
    const groups=new Map<number,Edge[]>()
    for(const edge of focus.connections){
      if(step.filter&&edge.kind!==step.filter)continue
      const target=edge.source===focus.id?edge.target:edge.source
      if(!groups.has(target))groups.set(target,[])
      groups.get(target)!.push(edge)
    }
    const priority=Object.keys(relations)
    const weight=(e:Edge)=>priority.indexOf(e.kind)
    const group=[...groups].map(([id,links])=>({id,node:nodes[id],links:links.sort((a,b)=>weight(a)-weight(b))}))
    return group.sort((a,b)=>weight(a.links[0])-weight(b.links[0]))
  },[focus,nodes,step.filter])
  const shown=adjacent.slice(step.offset,step.offset+batch)
  const preview=shown.find(x=>x.id===hover)
  const detail=preview?.node||center
  const title=(n:Node)=>[n.bookId&&n.kind!=='book'?bookNames.get(n.bookId):'',counts(n),n.title].filter(Boolean).join(' / ')
  const subtitle=preview?.links.find(e=>e.kind==='manual')?.note||detail.excerpt
  function visit(id:number){
    inspect(undefined)
    if(id!==focus.id)setTrail(prev=>[...prev.slice(-99),{id,offset:0,filter:''}])
  }
  function update(next:Partial<Step>){
    inspect(undefined)
    setTrail(old=>[...old.slice(0,-1),{...step,...next}])
  }
  function branch(i:number){
    const right=i%2===1
    const rows=Math.ceil((shown.length-(right?1:0))/2)
    const y=rows<2?50:(Math.floor(i/2)+.5)*100/rows
    return {right,y,d:'M 500 200 C '+(right?'680 200 610 ':'320 200 390 ')+(y*4)+' '+(right?702:298)+' '+(y*4)}
  }
  return <div className="pkg">
    <aside className="pkg-index">
      <div className="pkg-find"><Search size={15}/>
        <input type="search" placeholder="搜索节点与正文摘要" aria-label="搜索知识图谱" value={query}
          onChange={e=>{search(e.target.value);more(60)}} onKeyDown={e=>{
            if(e.key==='Enter'&&!e.nativeEvent.isComposing&&result[0])visit(result[0].id)
          }}/>
      </div>
      <div className="pkg-tabs">
        {(['topic','book','tag'] as Kind[]).map(kind=>
          <button key={kind} aria-pressed={!key&&tab===kind} onClick={()=>{search('');more(60);setTab(kind)}}>
            {typeLabel[kind]} <small>{byType[kind].length}</small>
          </button>)}
      </div>
      <nav key={tab+'-'+key} aria-label="选择图谱中心">
        {!result.length&&<p className="hint">{key?'没有匹配的节点':tab==='tag'?'给段落添加标签后，可在这里查看同标签的段落。':'尚无可串读的主题，请先为段落创建主题。'}</p>}
        {result.slice(0,limit).map(({node:n,id,connections})=>{
          const Icon=icon[n.kind]
          return <button key={id} title={title(n)} aria-current={focus.id===id} onClick={()=>visit(id)}>
            <Icon size={16}/><span>{n.title}{key&&n.pageNo&&<small>{bookNames.get(n.bookId!)} · {counts(n)}</small>}</span>
            <small>{connections.length}</small>
          </button>
        })}
        {result.length>limit&&<button className="link" onClick={()=>more(limit+60)}>显示更多 · 剩余 {result.length-limit} 项</button>}
      </nav>
      <div className="pkg-stat hint">已入库　{byType.page.length} 页 · {byType.block.length} 段</div>
    </aside>
    <section className="pkg-map">
      <div className="pkg-tools">
        <button className="btn" disabled={trail.length<2} onClick={()=>{inspect(undefined);setTrail(old=>old.slice(0,-1))}}><ArrowLeft size={15}/>上一步</button>
        <button className="btn" disabled={!home||home.id===focus.id} onClick={()=>home&&visit(home.id)}><LocateFixed size={15}/>当前页</button>
        <select aria-label="筛选图谱关系" value={step.filter}
          onChange={e=>update({filter:e.target.value as Step['filter'],offset:0})}>
          <option value="">全部关系</option>
          {options.map(kind=><option value={kind} key={kind}>{relations[kind]}</option>)}
        </select>
        <div className="pkg-pages">
          <span>{adjacent.length?step.offset+1+'–'+Math.min(step.offset+batch,adjacent.length):'0'} / {adjacent.length}</span>
          <button className="icon" title="上一组" aria-label="上一组节点" disabled={!step.offset}
            onClick={()=>update({offset:step.offset-batch})}><ChevronLeft size={17}/></button>
          <button className="icon" title="下一组" aria-label="下一组节点" disabled={step.offset+batch>=adjacent.length}
            onClick={()=>update({offset:step.offset+batch})}><ChevronRight size={17}/></button>
        </div>
      </div>
      <div className="pkg-canvas">
        <svg viewBox="0 0 1000 400" preserveAspectRatio="none" aria-hidden="true" className="pkg-curves">
          {shown.map(({id,links},i)=><path key={id} d={branch(i).d} className={'pkg-'+links[0].kind+(id===hover?' pkg-active':'')}/>)}
        </svg>
        <div className="pkg-core" title={title(center)} aria-live="polite">
          <small><CenterIcon size={15}/>{typeLabel[center.kind]}　{counts(center)}</small>
          <b>{center.title}</b>
        </div>
        {shown.map(({node:n,id,links},i)=>{
          const {right,y}=branch(i)
          const caption=links.map(e=>describe(e,focus.id,n)).join(' · ')
          const Icon=icon[n.kind]
          return <div key={id} style={{top:y+'%'}} className={'pkg-leaf pkg-'+links[0].kind+(right?' pkg-right':'')+(id===hover?' pkg-active':'')}
            onMouseEnter={()=>inspect(id)} onMouseLeave={()=>inspect(undefined)}
            onFocus={()=>inspect(id)} onBlur={()=>inspect(undefined)}>
            <button className="pkg-node" onClick={()=>visit(id)} title={caption+' · '+title(n)}>
              <small><Icon size={14}/><span>{caption}</span><em>{counts(n)}</em></small>
              <b>{n.title}</b>
            </button>
            {n.pageId&&<button className="icon" title="打开原稿对照" aria-label={'阅读 '+title(n)}
              onClick={()=>go(n.pageId!,n.blockId||'')}><ArrowUpRight size={17}/></button>}
          </div>
        })}
      </div>
      <div className="pkg-detail">
        <div className="pkg-info">
          <strong title={title(detail)}>{title(detail)}</strong>
          <span title={subtitle}>
            {subtitle||(detail.kind==='topic'?'按串读顺序展示该主题下的段落。':'点选相邻节点继续探索，点右上箭头回到原稿。')}
          </span>
        </div>
        {center.pageId&&<button className="btn primary" onClick={()=>go(center.pageId!,center.blockId||'')}>
          <BookOpen size={16}/>{center.located?'定位原稿':'阅读本页'}
        </button>}
      </div>
    </section>
  </div>
}

export default function Graph({tree,page,close,go}:Props){
  const [data,setData]=useState<Data>()
  const [error,say]=useState('')
  const [attempt,reload]=useState(0)
  useEffect(()=>{
    const controller=new AbortController()
    api<Data>('/graph',undefined,controller.signal).then(setData)
      .catch(e=>{if(!controller.signal.aborted)say(message(e))})
    return ()=>controller.abort()
  },[attempt])
  return <Modal width={1200} title="知识图谱" close={close}>
    {error?<div role="alert">{error}　<button className="btn" onClick={()=>{say('');reload(x=>x+1)}}>重试</button></div>
      :!data?<p className="hint">正在读取本机关联…</p>
      :data.nodes.length?<Explorer tree={tree} page={page} go={go} data={data}/>
      :<div className="about"><Network size={36}/><h3>尚无已入库的手记</h3>
        <p>将草稿确认入库后，即可在图谱中查看手记、主题与段落之间的关系。</p></div>}
  </Modal>
}
