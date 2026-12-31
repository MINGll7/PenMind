import {Fragment, memo, useState} from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {Check, ChevronDown, Plus, Trash2, X, ArrowUpRight} from 'lucide-react'
import type {Annotation,Block} from './types'

function pattern(query:string) {
  const key=query.trim().replace(/\s/g,'')
  if(!key || key.length>200) return null
  return new RegExp('('+Array.from(key,c=>'\\u{'+c.codePointAt(0)!.toString(16)+'}').join('\\s*')+')','iu')
}
export function matches(text:string | undefined | null, query:string) {
  return !!(text && pattern(query)?.test(text))
}
export function highlight(text:string, query:string) {
  const re=pattern(query)
  return re?text.split(re).map((part,i)=>i%2?<mark key={i}>{part}</mark>:part):text
}

type MdNode = {type:string, value?:string, children?:MdNode[], data?:{hName:string}}
function markPlugin(query:string){
  const re=pattern(query)
  function visit(node:MdNode) {
    node.children=node.children?.flatMap(child=>{
      if(child.type==='text'&&child.value&&re){
        return child.value.split(re).map((part,i)=>i%2?
          {type:'highlight',data:{hName:'mark'},children:[{type:'text',value:part}]} :
          {type:'text',value:part})
      }
      if(child.children)visit(child)
      return [child]
    })
  }
  return ()=>visit
}

export function safeUrl(url:string){
  try{
    const u=new URL(url)
    return /^https?:$/.test(u.protocol)&&!u.username&&!u.password?u.href:''
  }catch{return ''}
}

export const Markdown=memo(function Markdown({value,query=''}:{value:string;query?:string}){
  return <div className="pmr-md"><ReactMarkdown
    remarkPlugins={[remarkGfm,markPlugin(query)]}
    components={{
      img:({alt})=><span>{alt||'图片'}</span>,
      a:({href,children})=>safeUrl(href||'')?<a href={href} rel="noopener noreferrer" target="_blank">{children}</a>:<span>{children}</span>,
      input:({checked})=><span>{checked?'☑':'☐'}</span>
    }}
    urlTransform={url=>safeUrl(url)}
  >{value.replace(/  +\n/g,'\n')}</ReactMarkdown></div>
})

export function Callout({note,query}:{note:Annotation;query:string}){
  return <div className={'pmr-callout'+(note.kind==='校正'?' pmr-correct':'')}>
    <strong>{note.kind}</strong>
    <Markdown value={note.text} query={query}/>
    {(note.refs.length>0 || note.evidence)&&<div className="pmr-refs">
      {note.refs.map((source,i)=>{
        const url=safeUrl(source.url)
        return url?<a key={i} target="_blank" href={url} rel="noopener noreferrer" title={url}>
          {highlight(source.title||source.url,query)} <ArrowUpRight size={13}/>
        </a>:<span key={i}>{source.title}</span>
      })}
      {note.evidence&&<span>{note.evidence}</span>}
    </div>}
  </div>
}

type NoteEditorProps = {note:Annotation; update:(n:Annotation)=>void; remove:()=>void; autoFocus?:boolean}
function NoteEditor({note,update,remove,autoFocus}:NoteEditorProps){
  function modify(patch:Partial<Annotation>){
    update({...note,...patch,evidence:'我已修改 · 待核实'})
  }
  return <div className="pmr-note-editor">
    <div className="pmr-actions">
      <select aria-label="批注类型" value={note.kind} onChange={e=>modify({kind:e.target.value as Annotation['kind']})}>
        {['校正','补充','细化','出处'].map(t=><option key={t}>{t}</option>)}
      </select>
      <span className="pmr-spacer"/>
      <button onClick={()=>modify({refs:[...note.refs,{title:'',url:''}]})}><Plus size={14}/> 来源</button>
      <button className="pmr-danger" onClick={()=>confirm('删除这条批注和它的来源？可通过修改历史恢复。')&&remove()}>
        <Trash2 size={14}/> 删除批注
      </button>
    </div>
    <textarea aria-label="批注内容" rows={3} autoFocus={autoFocus} value={note.text}
      onChange={e=>modify({text:e.target.value})}/>
    {note.refs.map((source,i)=><div key={i} className="pmr-ref">
      <input aria-label="来源名称" placeholder="来源名称" value={source.title}
        onChange={e=>modify({refs:note.refs.map((s,j)=>i===j?{...s,title:e.target.value}:s)})}/>
      <input aria-label="来源网址" type="url" placeholder="https://…" value={source.url}
        aria-invalid={!!source.url&&!safeUrl(source.url)}
        onChange={e=>modify({refs:note.refs.map((s,j)=>i===j?{...s,url:e.target.value}:s)})}/>
      <button aria-label="移除来源" onClick={()=>modify({refs:note.refs.filter((_,j)=>i!==j)})}><X size={16}/></button>
    </div>)}
    {note.refs.some(s=>s.url&&!safeUrl(s.url))&&<small className="pmr-warning">请补全网址，只支持 HTTP 或 HTTPS 来源。</small>}
    {note.refs.length>0&&note.refs.every(r=>safeUrl(r.url))&&<label className="pmr-confirmed">
      <input type="checkbox" checked={!!note.evidence?.startsWith('我已核实')}
        onChange={e=>update({...note,evidence:e.target.checked?'我已核实 · '+new Date().toLocaleDateString():'我已修改 · 待核实'})}/>
      我已核对来源与批注内容
    </label>}
  </div>
}

export type Tab = '正文'|'识别稿'|'批注'|'我的补记'|'标签'
type EditorProps = {
  block:Block; tab:Tab; setTab:(tab:Tab)=>void; patch:(p:Partial<Block>)=>void; done:()=>void
}
function replacements(old:string,next:string,body:string){
  let pre=0,post=0
  while(pre<Math.min(old.length,next.length)&&old[pre]===next[pre])pre++
  while(post<Math.min(old.length,next.length)-pre&&old.at(-1-post)===next.at(-1-post))post++
  const before=old.slice(pre,old.length-post),after=next.slice(pre,next.length-post)
  if(!before||before.length>100||after.length>100||body.split(before).length!==2) return
  const start=body.indexOf(before)
  return {
    before,after, body:body.slice(0,start)+after+body.slice(start+before.length),
    left:body.slice(Math.max(0,start-10),start), right:body.slice(start+before.length,start+before.length+10)
  }
}
export function Editor({block,tab,setTab,patch,done}:EditorProps){
  const [preview,setPreview]=useState(false)
  const [tagText,setTagText]=useState(block.tags.join('，'))
  const [initialTranscript,setInitialTranscript]=useState(block.transcript)
  const notes=block.annotations
  const nextTranscript=block.transcript??''
  const replacement=replacements(initialTranscript??'',nextTranscript,block.body)
  const personal=tab==='我的补记'
  const content=tab==='正文'?block.body:personal?block.personal:nextTranscript
  return <div className="pmr-editor" onKeyDown={e=>{
    if(e.nativeEvent.isComposing)return
    if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();done()}
  }}>
    <div className="pmr-tabs">
      {(['正文','识别稿','批注','我的补记','标签'] as Tab[]).map(t=>
        <button key={t} aria-pressed={t===tab} onClick={()=>{setTab(t);setPreview(false)}}>{t}</button>)}
    </div>
    <Fragment key={tab}>
      {tab==='正文'&&<input className="pmr-title-input" aria-label="段落标题" placeholder="段落标题" autoFocus={!block.title}
        value={block.title} onChange={e=>patch({title:e.target.value})}/>}
      {tab==='标签'?<input aria-label="标签" placeholder="用逗号分隔多个标签" autoFocus value={tagText}
        onChange={e=>{setTagText(e.target.value);patch({tags:[...new Set(e.target.value.split(/[,，、]/).map(v=>v.trim()).filter(Boolean))]})}}/>
      :tab==='批注'?<>
        {notes.map((note,i)=>preview?<Callout key={i} note={note} query=""/>:<NoteEditor key={i}
          note={note} autoFocus={!note.text} update={n=>patch({annotations:notes.map((other,j)=>i===j?n:other)})}
          remove={()=>patch({annotations:notes.filter((_,j)=>i!==j)})}/>)}
        {!preview&&<button className="pmr-btn" onClick={()=>patch({annotations:[...notes,{kind:'补充',text:'',refs:[],evidence:'我添加的批注'}]})}>
          <Plus size={14}/> 添加批注
        </button>}
      </>:<>
        {preview?<Markdown value={content||'暂无内容'}/>:<textarea aria-label={tab} autoFocus={!!block.title||tab!=='正文'}
          value={content} rows={Math.min(16,Math.max(personal?3:5,content.split('\n').length+1))}
          placeholder={personal?'写下自己的理解…':tab==='识别稿'?'尚无逐字稿，可对照原稿补录。':'按原稿顺序整理，支持 Markdown'}
          onChange={e=>patch({[tab==='正文'?'body':personal?'personal':'transcript']:e.target.value})}/>}
        {tab==='识别稿'&&initialTranscript!==block.transcript&&<aside className="pmr-replace">
          {replacement?<><div>正文预览　{replacement.left}<del>{replacement.before}</del>
            <ins>{replacement.after}</ins>{replacement.right}</div>
            <button onClick={()=>{patch({body:replacement.body});setInitialTranscript(nextTranscript)}}>同时改正文</button></>:
            '已保留原正文，请对照改动逐处核对。'}
        </aside>}
      </>}
    </Fragment>
    <div className="pmr-actions">
      {tab!=='标签'&&<button onClick={()=>setPreview(v=>!v)}>{preview?'继续编辑':'Markdown 预览'}</button>}
      <span className="pmr-spacer"/>
      <button className="pmr-btn pmr-solid" title="Ctrl + Enter" onClick={done}><Check size={15}/> 完成</button>
    </div>
  </div>
}
