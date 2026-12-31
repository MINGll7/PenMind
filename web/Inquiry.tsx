import {useState} from 'react'
import {ArrowUpRight,Check,Copy,Search} from 'lucide-react'
import {api,message} from './api'
import {categoryPath,Modal} from './common'
import type {Library,Page} from './types'
import './inquiry.css'

type Props={tree:Library;page:Page|null;close:()=>void;go:(pid:string,bid:string)=>void}
type Doc={number:number;pageId:string;blockId:string;bookId:string;label:string;text:string}
type Preview={token:string;docs:Doc[];provider:string;endpoint:string;model:string;hasKey:boolean}
type Finding={text:string;condition:string;evidence:{number:number;quote:string}[]}
type Answer={message:string;findings:Finding[]}

export default function Inquiry({tree,page,close,go}:Props){
  const [conflict,mode]=useState(false), [query,ask]=useState(''), [scope,limit]=useState('')
  const [annotations,include]=useState(false),[preview,show]=useState<Preview>()
  const [selected,pick]=useState<number[]>([]), [answer,result]=useState<Answer>()
  const [busy,wait]=useState(false), [err,say]=useState(''), [copied,mark]=useState(false)
  const [consent,confirm]=useState(false), [spent,consume]=useState(false)
  const request={mode:conflict?'conflict':'answer',query:query.trim(),scope,annotations:!conflict&&annotations}
  const docs=preview?.docs??[]
  const countBooks=new Set(docs.filter(d=>selected.includes(d.number)).map(d=>d.bookId)).size
  const enough=selected.length>0&&(!conflict||countBooks>=2)

  function reset(){
    show(undefined);pick([]);result(undefined);say('');mark(false);confirm(false);consume(false)
  }
  async function retrieve(){
    if(busy||!query.trim())return
    reset();wait(true)
    try{
      const data=await api<Preview>('/inquiry/preview',request)
      show(data);pick(data.docs.slice(0,4).map(d=>d.number))
    }catch(e){say(message(e))}finally{wait(false)}
  }
  async function submit(){
    if(!preview||!consent||busy||!enough||spent)return
    wait(true);say('');consume(true)
    try{
      result(await api<Answer>('/inquiry/send',{...request,token:preview.token,selected,confirmed:true}))
    }catch(e){say(message(e)+' 请重新检索后再试。')}finally{wait(false);confirm(false)}
  }
  function open(d:Doc){close();go(d.pageId,d.blockId)}
  async function copy(){
    if(!answer)return
    const lines=[request.query,...answer.findings.flatMap(f=>[f.text,f.condition,...f.evidence.map(c=>
      '「'+c.quote+'」 — '+docs[c.number-1].label)]),answer.message]
    try{await navigator.clipboard.writeText(lines.filter(Boolean).join('\n\n'));mark(true)}
    catch{say('无法访问剪贴板，请选中文字后复制。')}
  }
  const title=conflict?'跨手记冲突检测':'知识库问答'
  const tip=busy?(preview?'正在根据所选摘录分析…':'正在本机检索…'):
    answer?'本次结果仅在当前窗口显示。':preview&&!preview.hasKey?'未配置 API Key，仍可查看全部本地检索结果。':
    preview?.docs.length&&!enough?(conflict?'请从至少两本手记中选择摘录。':'请至少选择一段。'):''
  return <Modal title="烂笔头 · 查阅手记" width={890} close={close} actions={<>
    <span className={'footmsg'+(err?' danger':'')} role="status">{err||tip}</span>
    {answer&&<button className="btn" onClick={copy}>{copied?<Check size={15}/>:<Copy size={15}/>}{copied?'已复制':'复制结果与依据'}</button>}
    <button className="btn" onClick={close}>{answer||spent?'关闭':'取消'}</button>
    {!answer&&!!docs.length&&<button className="btn primary" onClick={submit}
      disabled={busy||spent||!enough||!consent||!preview?.hasKey}>{conflict?'发送并比对':'发送并回答'}</button>}
  </>}>
    <div className="tabs">{['知识库问答','跨手记冲突检测'].map((t,i)=>
      <button key={t} className={conflict===!!i?'current':''} disabled={busy} onClick={()=>{
        if(conflict!==!!i){reset();mode(!!i);limit('')}
      }}>{t}</button>)}</div>
    <div className="pmi-query">
      <input aria-label={title} autoFocus value={query} maxLength={400} disabled={busy}
        placeholder={conflict?'输入要比较的概念，例如 KV Cache':'例如，KV Cache 能减少哪些计算？'}
        onChange={e=>{reset();ask(e.target.value)}} onKeyDown={e=>{
          if(e.key==='Enter'&&!e.nativeEvent.isComposing)void retrieve()
        }}/>
      <select aria-label="检索范围" value={scope} disabled={busy} onChange={e=>{reset();limit(e.target.value)}}>
        <option value="">全部已入库手记</option>
        {!conflict&&page&&!page.draft&&<option value={page.id}>当前页</option>}
        {tree.categories.length>0&&<optgroup label="分类与子分类">
          {tree.categories.map(c=><option key={c.id} value={c.id}>{categoryPath(tree,c.id)}</option>)}
        </optgroup>}
        {!conflict&&tree.books.length>0&&<optgroup label="指定手记">{tree.books.map(b=>
          <option key={b.id} value={b.id}>{b.name}</option>)}</optgroup>}
      </select>
      <button className="btn primary" onClick={retrieve} disabled={busy||!query.trim()}><Search size={15}/>本地检索</button>
    </div>
    <div className="pmi-guide">
      {!conflict&&<label className="tick"><input type="checkbox" checked={annotations} disabled={busy}
        onChange={e=>{reset();include(e.target.checked)}}/>包含批注</label>}
      <span>{conflict?'只比较不同手记中与主题相关的正文。':'按关键词从已入库的段落中查找。'}先在本机检索，确认后才发送。</span>
    </div>
    {preview&&!docs.length&&<p className="call">没有找到相关段落。试试更短的关键词，或扩大检索范围。</p>}
    {answer&&<section className="pmi-answer">
      <h3>{conflict?'可能存在分歧的判断':'根据所选手记整理'}</h3>
      {answer.findings.map((f,i)=><div className="pmi-finding" key={i}>
        <strong>{f.text}</strong>
        {f.condition&&<p>{f.condition}</p>}
        {f.evidence.map((c,j)=>{const d=docs[c.number-1];return <button key={j} onClick={()=>open(d)}>
          <span>「{c.quote}」</span> {d.label} <ArrowUpRight size={14}/></button>})}
      </div>)}
      {answer.message&&<p>{answer.message}</p>}
      {!!answer.findings.length&&<div className="hint">引文已与所选摘录比对。判断由模型生成，请结合原稿核对。</div>}
    </section>}
    {preview&&!!docs.length&&!answer&&<>
      <div className="split"><h3>本地匹配 {docs.length} 段</h3>
        <span className="hint">按相关度最多展示 12 段　·　已选择 {selected.length} / 8</span></div>
      <div className="pmi-list">
        {docs.map(d=><section key={d.number} className={selected.includes(d.number)?'chosen':''}>
          <div className="split">
            <label className="tick"><input type="checkbox" checked={selected.includes(d.number)}
              disabled={busy||spent||(!selected.includes(d.number)&&selected.length>=8)}
              onChange={e=>{confirm(false);pick(e.target.checked?[...selected,d.number]:selected.filter(n=>n!==d.number))}}/>
              {d.number}　{d.label}</label>
            <button className="link" disabled={busy} onClick={()=>open(d)}>看原稿 <ArrowUpRight size={13}/></button>
          </div>
          <div>{d.text}</div>
        </section>)}
      </div>
      {preview.hasKey&&!spent&&<div className="pmi-consent">
        <strong>{preview.provider} · {preview.model}</strong>　{preview.endpoint}
        <div>发送上方问题、勾选的摘录文字及匿名编号，按 API 用量计费。不发送原图、个人补记或其他段落，不联网检索。</div>
        <label className="tick"><input type="checkbox" checked={consent} disabled={!enough||busy}
          onChange={e=>confirm(e.target.checked)}/>我同意将问题和所选 {selected.length} 段发给该服务商</label>
      </div>}
    </>}
  </Modal>
}
