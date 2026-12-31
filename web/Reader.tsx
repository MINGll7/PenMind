import {useState, useLayoutEffect, useEffect, useCallback, useRef} from 'react'
import type {ReactNode} from 'react'
import {
  PanelLeft, ArrowLeft, ArrowRight, Ellipsis, ChevronDown, ChevronUp, Pencil, Plus,
  Focus, Scan, History, WandSparkles, Eye, EyeOff, Check, Trash2, ArrowUp, ArrowDown,
  Tags, FilePenLine, ClipboardPenLine, BookOpen, CircleHelp, Undo2, Link2
} from 'lucide-react'
import {ReaderScan, type ScanHandle} from './ReaderScan'
import {Markdown,Callout,Editor,highlight,matches,type Tab} from './ReaderText'
import type {ReaderProps,Block,Link} from './types'
import './reader.css'

const number=(n:number)=>String(n).padStart(2,'0')
const ignored=(el:HTMLElement)=>el.closest('button, a, input, textarea, select, [role=menu], [contenteditable]')
const readRatio=()=>{
  const n=Number(localStorage.getItem('penmind.split'))
  return n>=30&&n<=65?n:45
}
function Menu({label,children,trigger}:{label:string;children:ReactNode;trigger?:ReactNode}){
  const button=useRef<HTMLButtonElement>(null)
  const popup=useRef<HTMLDivElement>(null)
  const [open,setOpen]=useState(false)
  useLayoutEffect(()=>{
    if(!open)return
    const el=popup.current!
    function close(){setOpen(false)}
    function outside(e:Event){
      if(!button.current?.contains(e.target as Node)&&!el.contains(e.target as Node))close()
    }
    function key(e:KeyboardEvent){
      if(e.key==='Escape'){e.stopPropagation();e.preventDefault();close();button.current?.focus()}
    }
    const rect=button.current!.getBoundingClientRect()
    el.style.right=Math.max(8,window.innerWidth-rect.right)+'px'
    el.style.top=(rect.bottom+el.offsetHeight+12>window.innerHeight?
      Math.max(8,rect.top-el.offsetHeight-6):rect.bottom+6)+'px'
    window.addEventListener('pointerdown',outside,true)
    window.addEventListener('scroll',outside,true)
    window.addEventListener('resize',close)
    window.addEventListener('keydown',key,true)
    return ()=>{
      window.removeEventListener('pointerdown',outside,true)
      window.removeEventListener('scroll',outside,true)
      window.removeEventListener('resize',close)
      window.removeEventListener('keydown',key,true)
    }
  },[open])
  return <>
    <button ref={button} className={trigger?'':'pmr-icon'} onClick={()=>setOpen(!open)} aria-expanded={open}
      aria-label={label} title={label}>{trigger||<Ellipsis size={19}/>}</button>
    {open&&<div ref={popup} role="menu" aria-label={label} className="pmr-menu" onClick={()=>setOpen(false)}>{children}</div>}
  </>
}

export default function Reader(props:ReaderProps){
  const [hidden,setHidden]=useState(()=>localStorage.getItem('penmind.text')==='1')
  const [ratio,setRatio]=useState(readRatio)
  useEffect(()=>localStorage.setItem('penmind.text',hidden?'1':'0'),[hidden])
  useEffect(()=>localStorage.setItem('penmind.split',String(ratio)),[ratio])
  return <Spread key={props.page.id} {...props} hidden={hidden} toggle={()=>setHidden(v=>!v)} ratio={ratio}
    resize={n=>setRatio(Math.max(30,Math.min(65,n)))}/>
}

type ViewProps=ReaderProps&{hidden:boolean;toggle:()=>void;ratio:number;resize:(n:number)=>void}
function Spread({page,book,selected,query,saveStatus,onSelect,onChange,onGo,onHistory,onParse,
  onPublish,onToggleNav,onFlush,onLinks,hidden,toggle,ratio,resize}:ViewProps) {
  const pageIndex=book.pages.findIndex(p=>p.id===page.id)
  const container=useRef<HTMLDivElement>(null)
  const scrollPane=useRef<HTMLDivElement>(null)
  const sheet=useRef<ScanHandle>(null)
  const skipScroll=useRef('')
  const [open,setOpen]=useState(new Set<string>())
  const [showOriginal,setShowOriginal]=useState(new Set<string>())
  const [edit,setEdit]=useState<{id:string;tab:Tab}|null>(null)
  const [editTitle,setEditTitle]=useState(false)
  const [editNote,setEditNote]=useState(false)
  const [undo,setUndo]=useState<{label:string;blocks:Block[]}|null>(null)
  const related=page.links.filter(l=>!l.kind||l.kind==='关联手记')
  const continuation=page.links.filter(l=>l.kind&&l.kind!=='关联手记')
  const selectedBlock=page.blocks.find(b=>b.id===selected)
  const canPrev=pageIndex>0,canNext=pageIndex>=0&&pageIndex+1<book.pages.length
  const allOpen=page.blocks.every(b=>!b.annotations.length||open.has(b.id))
  const hasNotes=page.blocks.some(b=>b.annotations.length)
  const pending=page.blocks.filter(b=>b.warnings?.length||!b.regions.length).length
  const go=(l:Link)=>onGo(l.pageId,l.blockId)
  const links=(list:Link[])=>list.map((l,i)=>
    <button key={i} onClick={()=>go(l)}>{l.kind!=='关联手记'&&l.kind&&<strong>{l.kind}　</strong>}{l.label}</button>)
  const patch=(id:string,p:Partial<Block>)=>{
    setUndo(null)
    onChange({...page,blocks:page.blocks.map(b=>b.id===id?{...b,...p,edited:true}:b)})
  }
  function closeEditor(){
    setEdit(null);setEditNote(false);setEditTitle(false)
    onFlush?.()
  }
  const row=useCallback((id:string)=>scrollPane.current?.querySelector<HTMLElement>('[data-pmr-id="'+CSS.escape(id)+'"]'),[])
  const reveal=useCallback((id:string,center=true)=>{
    requestAnimationFrame(()=>{
      const el=row(id), pane=scrollPane.current
      if(!el||!pane)return
      const {top,bottom,height}=el.getBoundingClientRect(),bounds=pane.getBoundingClientRect()
      if(!center&&top>=bounds.top&&bottom<=bounds.bottom)return
      pane.scrollTop+=top-bounds.top-(center?Math.max(0,(pane.clientHeight-height)/2):8)
    })
  },[row])
  useLayoutEffect(()=>{
    if(selected && skipScroll.current!==selected)reveal(selected)
    skipScroll.current=''
  },[selected,reveal])
  useEffect(()=>{
    if(!query||!selectedBlock)return
    const b=selectedBlock
    if(matches(b.transcript,query))setShowOriginal(old=>new Set(old).add(b.id))
    if(b.annotations.some(n=>matches(n.text,query)||n.refs.some(r=>matches(r.title,query)))){
      setOpen(old=>new Set(old).add(b.id))
    }
  },[query,selected])
  useEffect(()=>{
    function key(e:KeyboardEvent){
      if(e.defaultPrevented||e.altKey||e.ctrlKey||e.metaKey||e.isComposing||document.querySelector('dialog[open], [aria-modal=true], .pmr-menu'))return
      if(e.key==='Escape'&&(edit||editTitle||editNote)){
        e.preventDefault();closeEditor();return
      }
      if((e.target as HTMLElement).closest('input,select,textarea,[contenteditable],[role=separator]')||sheet.current?.busy())return
      if(e.key==='ArrowLeft'&&canPrev){e.preventDefault();onGo(book.pages[pageIndex-1].id)}
      if(e.key==='ArrowRight'&&canNext){e.preventDefault();onGo(book.pages[pageIndex+1].id)}
    }
    window.addEventListener('keydown',key)
    return ()=>window.removeEventListener('keydown',key)
  })
  function pick(id:string,show=false){
    const b=page.blocks.find(block=>block.id===id)
    if(!b)return
    if(edit&&edit.id!==id)closeEditor()
    if(id!==selected)skipScroll.current=id
    onSelect(id)
    sheet.current?.focus(b,show)
  }
  function focusBlock(b:Block,tab:Tab){
    pick(b.id);setEdit({id:b.id,tab});setEditTitle(false);setEditNote(false)
    reveal(b.id,false)
  }
  function locate(b:Block){
    pick(b.id);sheet.current?.locate(b)
  }
  function structural(label:string,blocks:Block[]){
    setUndo({label,blocks:page.blocks})
    onChange({...page,blocks})
  }
  function add(pos:number){
    const b:Block={id:crypto.randomUUID(),title:'',body:'',transcript:null,annotations:[],regions:[],personal:'',tags:[],origin:'手动添加',edited:true}
    const blocks=[...page.blocks]
    blocks.splice(pos,0,b)
    structural('添加段落',blocks)
    onSelect(b.id);setEdit({id:b.id,tab:'正文'});reveal(b.id)
  }
  function remove(b:Block){
    if(!confirm('删除「'+(b.title||'未题段落')+'」及其批注和补记？可通过修改历史恢复。'))return
    structural('删除段落',page.blocks.filter(block=>block.id!==b.id))
    if(selected===b.id)onSelect('')
  }
  function move(index:number,step:number){
    const blocks=[...page.blocks]
    const [b]=blocks.splice(index,1)
    blocks.splice(index+step,0,b)
    structural('移动段落',blocks)
    onSelect(b.id); reveal(b.id)
  }
  function fold(b:Block){
    pick(b.id)
    const n=new Set(open)
    if(n.has(b.id))n.delete(b.id);else n.add(b.id)
    setOpen(n)
  }
  function showTranscript(b:Block){
    pick(b.id)
    const n=new Set(showOriginal)
    if(n.has(b.id))n.delete(b.id);else n.add(b.id)
    setShowOriginal(n);reveal(b.id,false)
  }
  return <main className={'pmr-root'+(hidden?' pmr-hidden':'')}
    onBlur={e=>{if((e.target as HTMLElement).matches('input,textarea,select'))onFlush?.()}}>
    <header className="pmr-header">
      <button className="pmr-icon" title="切换目录" aria-label="切换目录" onClick={onToggleNav}><PanelLeft size={19}/></button>
      <div className="pmr-no">{number(pageIndex+1)}</div>
      {editTitle?<div className="pmr-edit-title">
        <input aria-label="页标题" value={page.title} onChange={e=>onChange({...page,title:e.target.value})} autoFocus/>
        <input aria-label="目录短标题" placeholder="目录短标题" value={page.nav} onChange={e=>onChange({...page,nav:e.target.value})}/>
        <button className="pmr-icon" aria-label="保存标题" onClick={closeEditor}><Check size={18}/></button>
      </div>:<h1 title={book.name+' / '+page.title}>{highlight(page.title||'未命名页',query)}</h1>}
      <span className="pmr-spacer"/>
      <span className="pmr-count">{number(pageIndex+1)} / {number(book.pages.length)}</span>
      <button className="pmr-turn" disabled={!canPrev} onClick={()=>onGo(book.pages[pageIndex-1].id)} title="上一页" aria-label="上一页"><ArrowLeft size={16}/><span>上页</span></button>
      <button className="pmr-turn" disabled={!canNext} onClick={()=>onGo(book.pages[pageIndex+1].id)} title="下一页" aria-label="下一页"><span>下页</span><ArrowRight size={16}/></button>
      <button className="pmr-btn" onClick={()=>{toggle();if(selected)reveal(selected)}} title={hidden?'显示原稿':'隐藏原稿'}>
        {hidden?<Eye size={15}/>:<EyeOff size={15}/>} {hidden?'显示原稿':'隐藏原稿'}
      </button>
      <Menu label="本页操作">
        <button onClick={()=>setEditTitle(true)}><Pencil size={15}/> 编辑页标题和目录名</button>
        <button onClick={()=>add(page.blocks.length)}><Plus size={15}/> 添加段落</button>
        <button onClick={()=>{setEditNote(true);setEdit(null)}}><FilePenLine size={15}/> 本页补记</button>
        <button onClick={()=>onLinks?.()}><Link2 size={15}/> 双向关联</button>
        <button onClick={onHistory}><History size={15}/> 修改历史</button>
        <button onClick={()=>onParse()}><WandSparkles size={15}/> {page.blocks.length?'重新解析整页':'解析本页'}</button>
        <button onClick={()=>sheet.current?.crop()}><Scan size={15}/> 框选局部解析</button>
      </Menu>
    </header>
    {page.draft&&<div className="pmr-publish">
      <span className="pmr-draft"><FilePenLine size={15}/>本机草稿</span>
      <div id="draft-guide">
        <span>{!page.blocks.length?'可先解析或手动录入。':pending?'还有 '+pending+' 段待核对或定位。':'请对照原稿校对。'}</span>
        草稿自动保存，搜索时选「仅草稿」。入库后可在「全部手记」中搜索，仍可编辑。
      </div>
      <button className="pmr-btn pmr-solid" aria-describedby="draft-guide" onClick={onPublish}>
        <Check size={15}/>确认入库
      </button>
    </div>}
    <div className="pmr-workspace" ref={container}
      style={{gridTemplateColumns:hidden?'minmax(0,1fr)':`minmax(0,${ratio}fr) 28px minmax(0,${100-ratio}fr)`}}>
      <ReaderScan page={page} hidden={hidden} selected={selected} ref={sheet}
        pick={id=>{closeEditor();onSelect(id);reveal(id)}} update={(id,regions)=>patch(id,{regions})} parse={onParse}/>
      {!hidden&&<div className="pmr-resize" role="separator" tabIndex={0} aria-label="调整原稿宽度" aria-orientation="vertical"
        aria-valuemin={30} aria-valuemax={65} aria-valuenow={Math.round(ratio)}
        onDoubleClick={()=>resize(45)}
        onKeyDown={e=>{
          if(e.key==='ArrowLeft')resize(ratio-2)
          if(e.key==='ArrowRight')resize(ratio+2)
        }}
        onPointerDown={e=>{e.preventDefault();e.currentTarget.setPointerCapture(e.pointerId)}}
        onPointerMove={e=>{
          if(!e.currentTarget.hasPointerCapture(e.pointerId))return
          const rect=container.current!.getBoundingClientRect()
          resize((e.clientX-rect.left-14)/(rect.width-28)*100)
        }}
      />}
      <section className="pmr-written" aria-label="顺稿整理">
        <div className="pmr-bar">
          <strong>顺稿整理</strong>
          {!page.draft&&<span className="pmr-origin">{page.origin==='ai'?'烂笔头':page.origin}</span>}
          <span role="status" className="pmr-save" title={saveStatus}>{saveStatus}</span>
          <span className="pmr-spacer"/>
          {undo&&<button className="pmr-icon" title={'撤销'+undo.label} aria-label={'撤销'+undo.label}
            onClick={()=>{onChange({...page,blocks:undo.blocks});setUndo(null)}}><Undo2 size={16}/></button>}
          {hasNotes&&<button className="pmr-btn" onClick={()=>setOpen(new Set(allOpen?[]:page.blocks.map(b=>b.id)))}>
            {allOpen?'收起':'展开'}本页批注
          </button>}
          <button className="pmr-icon" aria-label="添加段落" title="添加段落" onClick={()=>add(page.blocks.length)}><Plus size={18}/></button>
        </div>
        <div className="pmr-feed" ref={scrollPane}>
          {!!continuation.length&&<div className="pmr-continue">{links(continuation)}</div>}
          {page.warnings?.map((w,i)=><div className="pmr-warning" key={i}>{w}</div>)}
          {!page.blocks.length&&<div className="pmr-empty">
            <BookOpen size={34} strokeWidth={1.35}/>
            <h2>原稿已保存在本机</h2>
            <p>可以对照原稿手动录入，也可以交给烂笔头整理。</p>
            <div className="pmr-actions">
              <button className="pmr-btn pmr-solid" onClick={()=>add(0)}><Plus size={15}/> 手动添加段落</button>
              <button className="pmr-btn" onClick={()=>onParse()}><WandSparkles size={15}/> 解析本页</button>
            </div>
          </div>}
          {page.blocks.map((b,i)=>{
            const active=b.id===selected
            const isOpen=open.has(b.id)
            const notes=b.annotations
            const correct=notes.some(n=>n.kind==='校正')
            const show=showOriginal.has(b.id)
            const warnings=b.warnings||[]
            return <article className={'pmr-row'+(active?' pmr-active':'')} key={b.id} data-pmr-id={b.id}
              onClick={e=>{
                if(ignored(e.target as HTMLElement)||window.getSelection()?.toString()||edit?.id===b.id)return
                pick(b.id)
              }}>
              <div className="pmr-row-header">
                <button className="pmr-index" aria-label={'对照原稿第 '+(i+1)+' 段'} title="对照原稿" onClick={()=>pick(b.id,true)}>{number(i+1)}</button>
                <h2>{highlight(b.title||'未题段落',query)}</h2>
                {b.edited&&<span className="pmr-author">我改过</span>}
                {!b.regions.length&&<button className="pmr-unlocated" onClick={()=>locate(b)}>待定位</button>}
                {!!notes.length&&<button className={'pmr-fold'+(correct?' pmr-correct':'')} aria-expanded={isOpen}
                  onClick={()=>fold(b)}>{notes.length===1?notes[0].kind:(correct?'含校正 ':'批注 ')+notes.length}
                  {isOpen?<ChevronUp size={14}/>:<ChevronDown size={14}/>}
                </button>}
              </div>
              <div className="pmr-row-body">
                {edit?.id===b.id?
                  <Editor block={b} tab={edit.tab} setTab={tab=>setEdit({id:b.id,tab})} patch={p=>patch(b.id,p)} done={closeEditor}/>:
                <>
                  {show&&<div className="pmr-transcript"><strong>识别稿</strong>
                    <span>{highlight(b.transcript||(page.origin==='旧库导入'?'旧版未提供逐字稿':'暂无逐字稿'),query)}</span>
                  </div>}
                  <Markdown value={b.body} query={query}/>
                  {b.marks?.map((mark,j)=><span key={j} className="pmr-mark">{mark}</span>)}
                  {warnings.map((warning,j)=><div className="pmr-warning" key={j}>
                    <CircleHelp size={15}/>{warning}
                    <button onClick={()=>patch(b.id,{warnings:warnings.filter((_,k)=>k!==j)})}>已核对</button>
                  </div>)}
                  {isOpen&&notes.map((note,j)=><Callout key={j} note={note} query={query}/>)}
                  {b.personal&&<div className="pmr-personal"><strong>我的补记</strong><Markdown value={b.personal} query={query}/></div>}
                  {!!b.tags.length&&<div className="pmr-tags">
                    {b.tags.map((t,j)=><button onClick={()=>focusBlock(b,'标签')} key={j}>#{highlight(t,query)}</button>)}
                  </div>}
                  {active&&<div className="pmr-actions pmr-tools">
                    <button onClick={()=>focusBlock(b,'正文')}><Pencil size={14}/> 编辑正文</button>
                    <button onClick={()=>focusBlock(b,'我的补记')}><Plus size={15}/> 我的补记</button>
                    <button onClick={()=>locate(b)}><Focus size={15}/> 调整定位</button>
                    <Menu label="更多段落操作" trigger={<>更多 <Ellipsis size={15}/></>}>
                      <button onClick={()=>showTranscript(b)}><Eye size={15}/>{show?'隐藏':'查看'}识别稿</button>
                      <button onClick={()=>focusBlock(b,'识别稿')}><FilePenLine size={15}/> 校对识别稿</button>
                      <button onClick={()=>focusBlock(b,'批注')}><ClipboardPenLine size={15}/> 编辑批注</button>
                      <button onClick={()=>focusBlock(b,'标签')}><Tags size={15}/> 编辑标签</button>
                      <button onClick={()=>add(i)}><Plus size={15}/> 上方插入段落</button>
                      <button onClick={()=>add(i+1)}><Plus size={15}/> 下方插入段落</button>
                      <button disabled={!i} onClick={()=>move(i,-1)}><ArrowUp size={15}/> 上移段落</button>
                      <button disabled={i===page.blocks.length-1} onClick={()=>move(i,1)}><ArrowDown size={15}/> 下移段落</button>
                      <button onClick={()=>b.regions.length?onParse(b.regions[0]):sheet.current?.crop()}><Scan size={15}/> {b.regions.length>1?'重新解析主框':'局部重新解析'}</button>
                      <button className="pmr-danger" onClick={()=>remove(b)}><Trash2 size={15}/> 删除段落</button>
                    </Menu>
                  </div>}
                </>}
              </div>
            </article>
          })}
          <div className="pmr-foot">
            {!!related.length&&<><strong>关联手记</strong><div>{links(related)}</div></>}
            <div className="pmr-actions">
              <button onClick={()=>add(page.blocks.length)}><Plus size={15}/> 添加段落</button>
              <button onClick={()=>setEditNote(true)}><FilePenLine size={15}/> {page.personal?'编辑本页补记':'添加本页补记'}</button>
            </div>
          </div>
          {editNote?<div className="pmr-editor" ref={el=>{if(el&&el!==document.activeElement?.parentNode)el.scrollIntoView({block:'nearest'})}}>
            <textarea autoFocus rows={5} aria-label="本页补记" placeholder="记下关于这一页的想法…" value={page.personal}
              onChange={e=>onChange({...page,personal:e.target.value})}/>
            <button className="pmr-btn pmr-solid" onClick={closeEditor}>完成</button>
          </div>:page.personal&&<div className="pmr-personal"><strong>本页补记</strong>
            <Markdown value={page.personal} query={query}/></div>}
        </div>
      </section>
    </div>
  </main>
}
