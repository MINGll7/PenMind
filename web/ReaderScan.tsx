import {forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState} from 'react'
import type {PointerEvent} from 'react'
import {Maximize2, Minimize2, Minus, Plus, RotateCcw, Scan, X} from 'lucide-react'
import type {Block, Box, Page} from './types'

type Mode = 'read' | 'locate' | 'crop'
type Scale = 'page' | 'width' | 'original' | number
type Spot = {x:number, y:number}
type Drag = {origin:Spot; screen:Spot; scroll:Spot; moved:boolean; corner?:string; base?:Box; previous:Box[]}
type Hit = {block:Block; box:Box; index:number}

export type ScanHandle = {
  focus:(block:Block, show?:boolean)=>void
  locate:(block:Block)=>void
  crop:()=>void
  busy:()=>boolean
}
type Props = {
  page:Page; selected:string; hidden:boolean
  pick:(id:string)=>void
  update:(id:string, regions:Box[])=>void
  parse:(box:Box)=>void
}

const clamp = (x:number, max=1, min=0) => Math.max(min,Math.min(max,x))
const boxStyle = (b:Box) => ({
  left:b.x*100+'%', top:b.y*100+'%', width:b.w*100+'%', height:b.h*100+'%'
})
const rectangle = (a:Spot,b:Spot):Box => ({
  x:Math.min(a.x,b.x), y:Math.min(a.y,b.y), w:Math.abs(a.x-b.x), h:Math.abs(a.y-b.y)
})
const usable=(b:Box)=>b.w>=.005&&b.h>=.005
function distance(a:Spot,b:Spot) { return Math.hypot(a.x-b.x,a.y-b.y) }
function dragBox(d:Drag, cursor:Spot) {
  const b = d.base
  if (!b || !d.corner) return rectangle(d.origin,cursor)
  if (d.corner==='move') return {...b,x:clamp(b.x+cursor.x-d.origin.x,1-b.w),y:clamp(b.y+cursor.y-d.origin.y,1-b.h)}
  return rectangle({x:d.corner.includes('e') ? b.x : b.x+b.w, y:d.corner.includes('s') ? b.y : b.y+b.h}, cursor)
}
function initialScale():Scale {
  const value = localStorage.getItem('penmind.scanZoom')
  if(value==='width' || value==='original') return value
  return Number(value)>0 ? clamp(Number(value),6,.3) : 'page'
}

export const ReaderScan = forwardRef<ScanHandle,Props>(function ReaderScan(
  {page,selected,hidden,pick,update,parse},ref
){
  const [mode,setMode] = useState<Mode>('read')
  const [full,setFull] = useState(false)
  const [target,setTarget] = useState('')
  const [draft,setDraft] = useState<Box[]>([])
  const [index,setIndex] = useState(0)
  const [owner,setOwner] = useState('')
  const [message,warn] = useState('')
  const [hits,setHits] = useState<Hit[]>([])
  const [savedScale,saveScale] = useState<Scale>(initialScale)
  const [fullScale,scaleFull] = useState<Scale>('page')
  const scale = full ? fullScale : savedScale
  const setScale = full ? scaleFull : saveScale
  const [image,setImage] = useState({w:0,h:0})
  const [bounds,setBounds] = useState({w:0,h:0})
  const [error,setError] = useState(false)
  const viewport = useRef<HTMLDivElement>(null)
  const paper = useRef<HTMLDivElement>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  const drag = useRef<Drag|null>(null)
  const initial = useRef<Box[]>([])
  const [focusTick,triggerFocus] = useState(0)
  const active = page.blocks.find(b=>b.id===(mode==='read'?selected:target))
  const regions = mode==='read'?active?.regions??[]:draft
  const current = mode==='read' && (owner!==selected||index>=regions.length) ? 0 : index
  const selectedRegion = regions[current]
  const clearing = mode==='locate' && initial.current.length>0 && draft.length===0
  const valid = clearing || (!!selectedRegion && draft.every(r=>r.w>0&&r.h>0))
  const show = full || !hidden
  const fitW = Math.max(0,bounds.w-4)/Math.max(1,image.w)
  const fit = Math.min(fitW,Math.max(0,bounds.h-4)/Math.max(1,image.h))
  const ratio = scale==='page' ? fit : scale==='width' ? fitW : scale==='original' ? 1 : scale*fit
  const percent = fit>0?Math.round(100*ratio/fit):100
  const boxes = page.blocks.flatMap(block=>block.regions.map((box,index)=>({block,box,index})))

  function reset() {
    setHits([]); setMode('read'); setIndex(0); drag.current = null
    warn('')
  }
  function start(next:Mode, block?:Block){
    reset()
    if (hidden) {scaleFull('page');setFull(true)}
    setMode(next)
    setTarget(block?.id??'')
    initial.current = block?.regions || []
    setDraft(initial.current)
    triggerFocus(t=>t+1)
  }
  useImperativeHandle(ref,()=>({
    focus(block,showScan=false){
      if(mode!=='read' && block.id!==target) return
      if(hidden && showScan) {scaleFull('page');setFull(true)}
      if(mode==='read'){setHits([]); setIndex(0); setOwner(block.id); triggerFocus(t=>t+1)}
    },
    locate:block=>start('locate',block),
    crop:()=>start('crop'),
    busy:()=>mode!=='read'||full
  }))
  useLayoutEffect(()=>{
    if (hidden && !full && mode!=='read') {scaleFull('page');setFull(true)}
  },[hidden,mode,full])
  useLayoutEffect(()=>{
    if (!show) return
    const dlg = dialog.current
    if (full) dlg?.showModal()
    const el = viewport.current!
    const measure=()=>setBounds(old=>old.w===el.clientWidth&&old.h===el.clientHeight?old:{w:el.clientWidth,h:el.clientHeight})
    measure()
    const observe = new ResizeObserver(measure)
    observe.observe(el)
    return ()=>{ observe.disconnect(); if(dlg?.open) dlg.close() }
  },[full,show])
  useLayoutEffect(()=>{
    if(!viewport.current || !paper.current || !image.w || drag.current) return
    const el = viewport.current
    const region = selectedRegion
    // Use the displayed image bounds, including stage padding and fractional
    // column widths. Scrolling and fit-to-width can both change the viewport.
    const frame=el.getBoundingClientRect(), rendered=paper.current.getBoundingClientRect()
    if(mode!=='read'&&!region)return
    el.scrollTo({
      left:region ? el.scrollLeft+rendered.left-frame.left+(region.x+region.w/2)*rendered.width-el.clientWidth/2 : (el.scrollWidth-el.clientWidth)/2,
      top:region ? el.scrollTop+rendered.top-frame.top+(region.y+region.h/2)*rendered.height-el.clientHeight/2 : 0
    })
  },[focusTick,current,ratio,selected,mode,full,show,image.w,image.h,bounds.w,bounds.h,
    selectedRegion?.x,selectedRegion?.y,selectedRegion?.w,selectedRegion?.h])
  useEffect(()=>{localStorage.setItem('penmind.scanZoom',String(savedScale))},[savedScale])
  useEffect(()=>{
    if(mode==='read'&&!hits.length) return
    function onEscape(e:KeyboardEvent){
      if(e.key!=='Escape'||document.querySelector('dialog[open]')!==dialog.current) return
      e.preventDefault();e.stopPropagation();reset()
      if(hidden)setFull(false)
    }
    window.addEventListener('keydown',onEscape,true)
    return ()=>window.removeEventListener('keydown',onEscape,true)
  },[mode,hits.length,hidden])

  function point(event:PointerEvent):Spot{
    const rect = paper.current!.getBoundingClientRect()
    return {x:clamp((event.clientX-rect.left)/rect.width), y:clamp((event.clientY-rect.top)/rect.height)}
  }
  function down(e:PointerEvent<HTMLDivElement>){
    if(e.button!==0||!e.isPrimary) return
    const corner = (e.target as HTMLElement).dataset.corner
    const el = viewport.current!
    drag.current = {origin:point(e),screen:{x:e.clientX,y:e.clientY},moved:false,
      scroll:{x:el.scrollLeft,y:el.scrollTop},corner,base:draft[index],previous:draft}
    warn('')
    setHits([])
    e.currentTarget.setPointerCapture(e.pointerId)
  }
  function move(e:PointerEvent<HTMLDivElement>){
    const d = drag.current
    if(!d || !e.isPrimary) return
    if(!d.moved && distance(d.screen,{x:e.clientX,y:e.clientY})<3) return
    d.moved = true
    if(mode==='read'){
      viewport.current!.scrollTo(d.scroll.x+d.screen.x-e.clientX,d.scroll.y+d.screen.y-e.clientY)
      return
    }
    const next = [...d.previous]
    next[index]=dragBox(d,point(e))
    setDraft(next)
  }
  function choose(h:Hit){
    pick(h.block.id);setOwner(h.block.id);setIndex(h.index);triggerFocus(t=>t+1);setHits([])
    if(full) setFull(false)
  }
  function up(e:PointerEvent<HTMLDivElement>){
    const d = drag.current
    if(!d || !e.isPrimary) return
    drag.current = null
    if(mode!=='read'){
      const box=dragBox(d,point(e))
      if(!d.moved||!usable(box)){
        setDraft(d.previous)
        if(!d.base||d.moved)warn('请拖动鼠标，框出一块有效区域。')
        return
      }
      const next=d.previous.slice()
      next[index]=box
      setDraft(next)
      return
    }
    if(d.moved) return
    const {x,y}=d.origin
    const matches = boxes.filter(({box:b})=> x>=b.x&&x<=b.x+b.w&&y>=b.y&&y<=b.y+b.h)
      .sort((a,b)=>a.box.w*a.box.h-b.box.w*b.box.h)
    if(matches.length>1) setHits(matches)
    else if(matches.length) choose(matches[0])
  }
  function apply(){
    if(!valid || drag.current)return
    if(clearing&&!confirm('清除该段的所有定位框？段落会保留并标为待定位。'))return
    if(mode==='locate') update(target,draft)
    if(mode==='crop' && draft[0]) parse(draft[0])
    reset()
    if(hidden || mode==='crop') setFull(false)
  }
  function remove(){
    warn('')
    setDraft(draft.filter((_,i)=>i!==index))
    setIndex(Math.max(0,index-1))
  }
  function zoom(delta:number){
    setScale(clamp(Math.round((percent+delta)/5)*.05,6,.3))
  }
  if (!show) return null
  const panel=<section className={'pmr-scan'+(full?' pmr-scan-full':'')} aria-label="手写原稿">
    <div className="pmr-bar">
      <strong>{mode==='locate'?'调整定位':mode==='crop'?'局部解析':'手写原稿'}</strong>
      <select className="pmr-fit" aria-label="原稿显示模式" value={typeof scale==='number'?'manual':scale}
        onChange={e=>setScale(e.target.value as Scale)}>
        <option value="page">适页</option><option value="width">适宽</option>
        <option value="original">原图</option>{typeof scale==='number'&&<option value="manual">缩放</option>}
      </select>
      <span className="pmr-spacer"/>
      <div className="pmr-scale">
        <button className="pmr-icon" aria-label="缩小" title="缩小" onClick={()=>zoom(-15)} disabled={percent<=30}><Minus size={15}/></button>
        <button title="重置为适页" onClick={()=>setScale('page')}>{percent}%</button>
        <button className="pmr-icon" aria-label="放大" title="放大" onClick={()=>zoom(15)} disabled={percent>=600}><Plus size={15}/></button>
      </div>
      <button className="pmr-btn pmr-view" title={full?'退出大图':'放大查看'} onClick={()=>{
        if(full&&hidden) reset()
        if(!full)scaleFull('page')
        setFull(!full)
      }}>{full?<Minimize2 size={15}/>:<Maximize2 size={15}/>}<span>{full?'退出大图':'放大查看'}</span></button>
    </div>
    <div className="pmr-canvas">
      <div ref={viewport} className="pmr-viewport">
        {error && <p className="pmr-warning">原稿图片读取失败，请检查本地文件。</p>}
        <div className="pmr-stage">
          <div className={'pmr-sheet pmr-'+mode+(percent>100?' pmr-pan':'')} ref={paper}
            style={{width:image.w*ratio,height:image.h*ratio}}
            onPointerDown={down} onPointerMove={move} onPointerUp={up}
            onLostPointerCapture={()=>{if(drag.current)setDraft(drag.current.previous);drag.current=null}}>
            <img src={page.image} alt={'第 '+page.sourcePage+' 页手写原稿'} draggable={false}
              onLoad={e=>{setError(false);setImage({w:e.currentTarget.naturalWidth,h:e.currentTarget.naturalHeight})}}
              onError={()=>setError(true)}/>
            {mode==='read'?boxes.map(h=><button
              key={h.block.id+'-'+h.index} title={h.block.title} aria-label={'定位段落 '+h.block.title}
              className={'pmr-box'+(selected===h.block.id?' pmr-picked':'')}
              onClick={e=>{if(!e.detail)choose(h)}} style={boxStyle(h.box)}/>):<>
              {initial.current.map((b,i)=><i key={i} className="pmr-box pmr-old" style={boxStyle(b)}/>)}
              {draft.map((b,i)=><div key={i} className={'pmr-box pmr-edited'+(i===index?' pmr-current':'')}
                style={boxStyle(b)} data-corner={i===index?'move':undefined}>
                {i===index&&['ne','se','sw','nw'].map(corner=><i key={corner} data-corner={corner}/>)}
              </div>)}
            </>}
          </div>
        </div>
      </div>
      {hits.length>0 && <div className="pmr-choices">
        <button className="pmr-icon" aria-label="关闭重叠区域列表" onClick={()=>setHits([])}><X size={16}/></button>
        <strong>这里有多个段落</strong>
        {hits.map(h=><button key={h.block.id+'-'+h.index} onClick={()=>choose(h)}>{h.block.title}</button>)}
      </div>}
    </div>
    <div className="pmr-caption">
      {mode==='read' ? <>
        <span>原稿第 {page.sourcePage} 页</span><span>·</span>
        {regions.length>1 ?
          <button onClick={()=>{setOwner(selected);setIndex((current+1)%regions.length)}}>区域 {current+1} / {regions.length}　切换</button> :
          active && !regions.length ?
            <button onClick={()=>start('locate',active)}>尚未定位，点此框选</button> :
            <span>{percent>100?'拖动平移，点击笔迹对照段落':'点选原稿，对照右侧段落'}</span>}
      </> : <>
        <span role="status">{message||(mode==='crop'?'拖出需要重新解析的区域，仅发送选区。':
          !selectedRegion&&draft.length?'请拖出新增的定位框。':'拖出新框，或拖动现有框与四角。虚线为原框。')}</span>
        <div className="pmr-actions">
          {mode==='locate' && <>
            {draft.length>1 && selectedRegion && <button onClick={()=>{warn('');setIndex((index+1)%draft.length)}}>区域 {index+1}/{draft.length}</button>}
            {draft.length>0&&!selectedRegion?
              <button onClick={()=>{warn('');setIndex(draft.length-1)}}>取消加框</button>:
              <button onClick={()=>{warn('');setIndex(draft.length)}} disabled={!selectedRegion}>＋ 加框</button>}
            <button onClick={remove} disabled={!selectedRegion}>删框</button>
          </>}
          <button title="撤销本次调整" onClick={()=>{warn('');setDraft(initial.current);setIndex(0)}}><RotateCcw size={15}/></button>
          <button onClick={()=>{reset();if(hidden)setFull(false)}}>取消</button>
          <button className="pmr-btn pmr-solid" disabled={!valid} onClick={apply}>
            {mode==='crop'?<><Scan size={15}/>核对范围</>:clearing?'清除定位':'确认定位'}
          </button>
        </div>
      </>}
    </div>
  </section>
  return full?<dialog ref={dialog} className="pmr-large" aria-label="放大查看原稿"
    onCancel={e=>{e.preventDefault();reset();setFull(false)}}>{panel}</dialog>:panel
})
