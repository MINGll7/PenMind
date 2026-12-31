import {useState} from 'react'
import {ShieldCheck, Check} from 'lucide-react'
import {Modal} from './common'
import {Callout} from './ReaderText'
import type {Annotation,Block,Box,Candidate,DiffProps} from './types'
import './ReaderDiff.css'

const names={title:'标题',nav:'目录短标题',transcript:'识别稿',body:'顺稿正文',annotations:'批注及出处',regions:'原稿定位',marks:'重点标记'}
type Field=keyof typeof names
type Item={
  key:string
  field:Field
  base:unknown
  current:unknown
  next:unknown
  protected:boolean
}
type Choice={mode:'keep'|'take'|'merge'; text?:string}
const textFields=['title','nav','body','transcript']
const blockFields:Exclude<Field,'nav'>[]=['title','transcript','body','annotations','marks','regions']
const equal=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b)
const norm=(text:string)=>text.normalize('NFKC').toLowerCase().replace(/\s+/gu,'')
function intersection(a:Box,b:Box){
  return Math.max(0,Math.min(a.x+a.w,b.x+b.w)-Math.max(a.x,b.x))*
         Math.max(0,Math.min(a.y+a.h,b.y+b.h)-Math.max(a.y,b.y))
}
function matchScore(a:Block,b:Block){
  const boxes=a.regions.flatMap(r=>b.regions.map(s=>{
    const area=intersection(r,s)
    return area/(r.w*r.h+s.w*s.h-area)
  }))
  const title=norm(a.title)
  return Math.max(0,...boxes)+(title&&title!=='未题段落'&&title===norm(b.title)?.6:0)+
    (a.body&&norm(a.body)===norm(b.body)?.6:0)
}
// Require one clear match in both directions. Ambiguity does not select an overwrite.
function suggestedTargets(proposals:Block[],current:Block[]){
  const scores=proposals.map(next=>current.map(b=>matchScore(next,b)))
  const targets:Record<string,string>={}
  scores.forEach((row,i)=>{
    const best=Math.max(0,...row)
    const idx=row.indexOf(best)
    if(best<.55||row.filter(score=>score>=best-.12).length!==1)return
    if(scores.some((r,j)=>j!==i&&r[idx]>=best-.12))return
    targets[proposals[i].id]=current[idx].id
  })
  return targets
}
function display(field:Field,value:unknown){
  if(value===undefined||value===null)return <span className="pmd-muted">未提供</span>
  if(value===''||Array.isArray(value)&&!value.length)return <span className="pmd-muted">空</span>
  if(field==='annotations')return (value as Annotation[]).map((n,i)=><Callout key={i} note={n} query=""/>)
  if(field==='regions')return (value as Box[]).map((r,i)=><div key={i}>{[r.x,r.y,r.w,r.h].map(v=>(v*100).toFixed(1)+'%').join(' · ')}</div>)
  return Array.isArray(value)?value.join('　'):String(value)
}
function item(key:string,field:Field,base:unknown,current:unknown,next:unknown,edited=false):Item[]{
  if(next===undefined||equal(current,next))return []
  const guarded=edited||base==null||!equal(base,current)||!next||(Array.isArray(next)&&!next.length)
  return [{key:key+':'+field,field,base,current,next,protected:guarded}]
}

const add='__new__'
export default function ReaderDiff({page,candidate,baseline,box,onApply,onClose}:DiffProps){
  const eligible=page.blocks.filter(b=>!box||b.regions.some(r=>intersection(r,box)>=r.w*r.h*.5))
  const [mapping,map]=useState(()=>suggestedTargets(candidate.blocks,eligible))
  const [choices,set]=useState<Record<string,Choice>>({})
  const [focus,select]=useState(candidate.blocks[0]?.id)
  const hero=page.title
  const top=box?[]:(['title','nav'] as const).flatMap(field=>
    item('page',field,baseline?.[field],page[field],candidate[field]))
  const rows=candidate.blocks.map(next=>{
    const target=mapping[next.id]
    const now=eligible.find(b=>b.id===target)
    const before=baseline?.blocks.find(b=>b.id===target)
    const changes=now?blockFields.flatMap(field=>
      item(next.id+':'+now.id,field,before?.[field],now[field],next[field],now.edited)):[]
    return {next,target,now,changes}
  })
  const unused=eligible.filter(b=>!rows.some(r=>r.target===b.id))
  const fields=[...top,...rows.flatMap(r=>r.changes)]
  const accepted=fields.filter(f=>choices[f.key]&&choices[f.key].mode!=='keep')
  const append=rows.filter(r=>r.target===add).length
  const currentRow=rows.find(r=>r.next.id===focus)
  const dirty=accepted.length+append>0
  const invalid=accepted.some(f=>f.field==='title'&&f.key.startsWith('page:')&&
    choices[f.key].mode==='merge'&&!choices[f.key].text?.trim())

  function apply(){
    if(!dirty||invalid)return
    const merged=structuredClone(page)
    // Keep missing baselines missing. Treat them as protected in future reviews.
    const base:Candidate=structuredClone(baseline??{title:'',nav:'',blocks:[]})
    function copy(changes:Item[],to:object,baselineTarget:object){
      for(const f of changes){
        const c=choices[f.key]
        if(!c||c.mode==='keep')continue
        Object.assign(to,{[f.field]:c.mode==='merge'?c.text:f.next})
        Object.assign(baselineTarget,{[f.field]:f.next})
      }
    }
    copy(top,merged,base)
    let cursor=-1
    for(const [index,{next,target,now,changes}] of rows.entries()){
      if(target===add){
        // New IDs cannot resurrect deleted blocks or steal an existing link.
        const fresh={...next,id:crypto.randomUUID(),personal:'',tags:[]}
        const following=rows.slice(index+1).find(row=>row.now)?.now
        const position=cursor>=0?cursor+1:following?
          merged.blocks.findIndex(b=>b.id===following.id):merged.blocks.length
        merged.blocks.splice(position,0,fresh)
        base.blocks.push(fresh);cursor=position
      }else if(now){
        cursor=merged.blocks.findIndex(b=>b.id===now.id)
        const dest=merged.blocks[cursor]
        const edits=changes.filter(f=>accepted.includes(f))
        if(!edits.length)continue
        let old=base.blocks.find(b=>b.id===now.id)
        if(!old){
          old={id:now.id} as Block
          base.blocks.push(old)
        }
        copy(edits,dest,old)
        dest.warnings=Array.from(new Set([...(dest.warnings||[]),...(next.warnings||[])]))
        if(edits.some(f=>choices[f.key].mode==='merge'))dest.edited=true
      }
    }
    merged.warnings=Array.from(new Set([...(merged.warnings||[]),...(candidate.warnings||[])]))
    onApply(merged,base)
  }
  function pair(next:Block,target:string){
    map({...mapping,[next.id]:target})
    select(next.id)
    set(Object.fromEntries(Object.entries(choices).filter(([k])=>!k.startsWith(next.id+':'))))
  }
  function choose(f:Item,mode:Choice['mode']){
    set({...choices,[f.key]:{mode,text:choices[f.key]?.text??String(f.current??'')}})
  }
  function acceptSafe(){
    const patch={...choices}
    fields.forEach(f=>{if(!f.protected&&!patch[f.key])patch[f.key]={mode:'take'}})
    set(patch)
  }
  function renderField(f:Item){
    const choice=choices[f.key]??{mode:'keep'}
    return <div className="pmd-field" key={f.key}>
      <div className="pmd-title"><strong>{names[f.field]}</strong>
        {f.protected&&<span>手动改动或依据不足，默认保留</span>}
      </div>
      {f.field==='regions'&&<small>框的位置依次为左、上、宽、高，占原稿的比例。</small>}
      <div className="pmd-original"><span>上次采纳</span>{display(f.field,f.base)}</div>
      <div className="pmd-pair">
        <div className={choice.mode==='keep'?'pmd-chosen':''}>
          <label><input type="radio" name={f.key} checked={choice.mode==='keep'} onChange={()=>choose(f,'keep')}/> 保留当前</label>
          {display(f.field,f.current)}
        </div>
        <div className={choice.mode==='take'?'pmd-chosen':''}>
          <label><input type="radio" name={f.key} checked={choice.mode==='take'} onChange={()=>choose(f,'take')}/> 采用新建议</label>
          {display(f.field,f.next)}
        </div>
      </div>
      {textFields.includes(f.field)&&<label><input type="radio" name={f.key} checked={choice.mode==='merge'} onChange={()=>choose(f,'merge')}/> 手动合并</label>}
      {choice.mode==='merge'&&<textarea aria-label={'合并'+names[f.field]} rows={4} value={choice.text}
        onChange={e=>set({...choices,[f.key]:{mode:'merge',text:e.target.value}})}/>}
    </div>
  }
  function addAll(){
    map(Object.fromEntries(candidate.blocks.map(b=>[b.id,add])))
    set(Object.fromEntries(top.map(f=>[f.key,{mode:'take'}])))
  }
  return <Modal title={(box?'局部解析':'整页解析')+' · 核对新建议'}
    width={1220} close={onClose}
    actions={<>
      <span className="footmsg">{invalid?'页标题不能为空':`将更新 ${accepted.length} 项，新增 ${append} 段。我的补记、标签和关联保持原样。`}</span>
      <button className="btn" onClick={onClose}>暂不处理</button>
      <button className="btn primary" onClick={apply} disabled={!dirty||invalid}>确认采用</button>
    </>}>
    <div className="pmr-diff pmd-layout">
      <div className="pmd-scan">
        <div className="pmd-title"><strong>原稿第 {page.sourcePage} 页</strong></div>
        <div className="pmd-sheet">
          <img src={page.image} alt={'手写原稿 · '+hero}/>
          {[...(box?[box]:[]),...(currentRow?.next.regions||[])].map((r,i)=>
            <i key={i} className={box&&!i?'pmd-crop':''} style={{top:r.y*100+'%',left:r.x*100+'%',width:r.w*100+'%',height:r.h*100+'%'}}/>)}
        </div>
        <div className="pmd-muted">橙色框对应当前建议{box?'，虚线框为发送选区':''}。</div>
      </div>
      <div className="pmd-content">
        <div className="pmd-intro"><ShieldCheck size={18}/> 修改前会保存历史版本，未采用的内容不会被覆盖。</div>
        <div className="pmd-tools">
          {!page.blocks.length&&!box&&!!candidate.blocks.length&&<button className="btn" onClick={addAll}>选用全部新段落及页标题</button>}
          {fields.some(f=>!f.protected)&&<button className="btn" onClick={acceptSafe}><Check size={14}/> 选择未改过的字段</button>}
          {dirty&&<button className="btn" onClick={()=>{map(suggestedTargets(candidate.blocks,eligible));set({})}}>重置选择</button>}
        </div>
        {candidate.warnings?.map((w,i)=><p className="pmr-warning" key={i}>{w}</p>)}
        {!!top.length&&<details className="pmd-row">
          <summary>页标题与目录名 · {top.length} 项差异</summary>{top.map(renderField)}
        </details>}
        {rows.map(({next,target,changes},i)=><details key={next.id} className="pmd-row"
          onToggle={e=>{if(e.currentTarget.open)select(next.id)}}
          open={i===0}>
          <summary onClick={()=>select(next.id)}>{String(i+1).padStart(2,'0')}　{next.title||'未题段落'}
            <span>{target===add?'新增':!target?'需指定对应段落':changes.length?changes.length+' 项差异':'内容相同'}</span>
          </summary>
          <label>对应位置
            <select value={target||''} onChange={e=>pair(next,e.target.value)} onFocus={()=>select(next.id)}>
              <option value="">不采用此建议</option>
              {eligible.map(b=><option key={b.id} value={b.id}
                disabled={rows.some(row=>row.target===b.id&&row.next.id!==next.id)}>
                {page.blocks.indexOf(b)+1} · {b.title||'未题段落'}
              </option>)}
              <option value={add}>添加为独立新段落</option>
            </select>
          </label>
          {!target||target===add?<div className="pmd-preview">
            {next.transcript&&<div className="pmd-original"><span>识别稿</span>{next.transcript}</div>}
            {next.body}
            {next.annotations.map((n,j)=><Callout note={n} query="" key={j}/>)}
          </div>:changes.map(renderField)}
          {next.warnings?.map((w,j)=><p key={j} className="pmr-warning">{w}</p>)}
        </details>)}
        {!!unused.length&&<div className="pmd-original"><span>未匹配到新建议，原样保留</span>
          {unused.map(b=>b.title||'未题段落').join('、')}</div>}
        {!rows.length&&!top.length&&<p className="pmd-muted">本次未识别到新内容。请关闭后在任务列表选择保留原稿。</p>}
      </div>
    </div>
  </Modal>
}
