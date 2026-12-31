import {useEffect, useState} from 'react'
import {ArrowUpRight, Check, RotateCcw} from 'lucide-react'
import type {Library, Page} from './types'
import {api, message} from './api'
import {Modal} from './common'
import {Markdown} from './ReaderText'
import './study.css'

type Props={tree:Library;page:Page|null;selected:string;close:()=>void;go:(pid:string,bid:string)=>void}
type Question={question:string;answer:string;block:string;source:string}
type Suggestion=Question&{title:string}
const grades={again:'忘记了',hard:'吃力',good:'记得',easy:'很轻松'}
const logs={...grades,skip:'跳过',reset:'重置'}
type Grade=keyof typeof grades
type Card=Question&{
 id:string;page:string;rev:number;label:string;due:string;paused:boolean;ready:boolean
 weak:boolean;recent:number;missed:number;enough:boolean;current:string;changed:boolean
 history:{day:string;action:keyof typeof logs;due:string}[];intervals:Record<Grade,number>
}
type Overview={cards:Card[];suggestions:Suggestion[];today:string}
type Form=Question&{page:string;id?:string;rev?:number;context?:string;label?:string}
const empty:Overview={cards:[],suggestions:[],today:''}

export default function Study({page, selected, close, go}:Props){
 const [data,set]=useState(empty),[tab,show]=useState(0),[form,edit]=useState<Form>()
 const [flipped,reveal]=useState(false),[dirty,typing]=useState(false)
 const [busy,wait]=useState(false),[error,warn]=useState(''),[note,say]=useState('')
 const [filter,search]=useState('')
 const {cards,suggestions}=data
 const ready=cards.filter(c=>c.ready),top=ready[0]
 const weak=cards.filter(c=>c.weak&&!c.changed&&!c.paused)
 const changed=cards.filter(c=>c.changed)
 const pool=tab===3?weak:cards
 const shown=pool.filter(c=>(c.label+' '+c.question+' '+c.answer).toLowerCase().includes(filter.trim().toLowerCase()))
 function choose(s?:Suggestion){
    edit(s&&page?{...s,page:page.id}:undefined)
    typing(false)
 }
 async function load(first=false){
    const v=await api<Overview>('/study'+(page?'?page='+encodeURIComponent(page.id):''))
    set(v);reveal(false)
    if(first){
      show(v.cards.length?0:1)
      choose(v.suggestions.find(s=>s.block===selected)||v.suggestions[0])
    }
 }
 const run=async(fn:()=>Promise<void>)=>{
    if(busy)return
    wait(true);warn('');say('')
    try{await fn()}catch(e){warn(message(e))}finally{wait(false)}
 }
 useEffect(()=>{void run(()=>load(true))},[page?.id])
 function leave(){return !busy&&(!dirty||confirm('放弃未保存的复习题改动？'))}
 function switchTab(n:number){
    if(n===tab&&!form?.id)return
    if(!leave())return
    show(n);search('');reveal(false);warn('');say('')
    choose(suggestions.find(s=>s.block===selected)||suggestions[0])
 }
 function change(action:string,c:Card){
   if(action==='reset'&&!confirm('从今天重新安排这张卡？保留历次记录，从本次重置后重新计算薄弱点。'))return
   void run(async()=>{
     await api('/study',{action,id:c.id,rev:c.rev})
     await load()
     say(action in grades?'已记录，下次在 '+c.intervals[action as Grade]+' 天后复习。':action==='skip'?'明天再复习这张卡。':'已更新复习安排。')
   })
 }
 function startEdit(c:Card){
   void run(async()=>{
     const p=await api<Page>('/page/'+encodeURIComponent(c.page))
     const b=p.blocks.find(b=>b.id===c.block)
     if(!b)throw new Error('原段已移除，请重新打开复习。')
     const corrections=b.annotations.filter(a=>a.kind==='校正').map(a=>'校正 · '+a.text)
     edit({id:c.id,rev:c.rev,question:c.question,answer:c.answer,page:c.page,block:c.block,source:c.current,
           label:c.label,context:[b.body,...corrections].join('\n\n')})
     typing(false)
   })
 }
 function save(f:Form){
   void run(async()=>{
     const {id,rev,question,answer,page,block,source}=f
     await api('/study',{action:id?'edit':'add',id,rev,question,answer,page,block,source})
     typing(false);await load();search('')
     if(id){choose(suggestions[0]);show(2);say('已更新复习卡，原笔记保持不变。')}
     else{choose(suggestions.find(s=>s.block!==block&&!cards.some(c=>c.page===page&&c.block===s.block))||suggestions[0])
          show(0);say('已加入今日复习。')}
   })
 }
 const source=(c:Card)=><button className="study-source" onClick={()=>go(c.page,c.block)}>{c.label} <ArrowUpRight size={14}/></button>
 const tabs=['今日复习 · '+ready.length, '本页出题','全部卡片 · '+cards.length,'薄弱点 · '+weak.length]
 const editing=tab===1||!!form?.id
 return <Modal title="间隔复习" width={820} close={()=>{if(leave())close()}} actions={<>
   <span className="footmsg" role="status">{error?<span className="danger">{error}</span>:busy?'正在读取或保存…':note||'题目、答案和评分只保存在本机。'}</span>
   {form?.id&&<button className="btn" disabled={busy} onClick={()=>switchTab(tab)}>取消编辑</button>}
   {editing&&form&&<button className="btn primary" disabled={busy||!form.question.trim()||!form.answer.trim()} onClick={()=>save(form)}><Check size={15}/>{form.id?'确认并保存':'加入复习'}</button>}
   <button className="btn" disabled={busy} onClick={()=>{if(leave())close()}}>关闭</button>
 </>}>
   <div className="tabs">{tabs.map((t,i)=><button key={i} disabled={busy} className={tab===i&&!form?.id?'current':''} onClick={()=>switchTab(i)}>{t}</button>)}</div>
   <div className="study">
    {editing&&<>
      {form?.id?<><h3>核对复习卡</h3><div className="hint">{form.label}</div>
        <p className="hint">修改题目或答案会重新安排复习，保留历史评分，薄弱点从改题后重新计算。</p>
        <details open className="study-origin"><summary>当前原段与校正批注</summary><Markdown value={form.context||'本段暂时没有正文'}/></details></>
       :!page||page.draft?<p>打开一页已确认入库的笔记，就能从原段出题。</p>
       :!suggestions.length?<p>本页没有适合自动出题的段落。请先补齐正文并处理待确认内容。</p>
       :<><label>出题段落 · {page.nav}
           <select value={form?.block||''} onChange={e=>{if(leave()){choose(suggestions.find(s=>s.block===e.target.value));warn('')}}}>
             {suggestions.map(s=><option key={s.block} value={s.block}>{s.title}{cards.some(c=>c.page===page.id&&c.block===s.block)?' · 已有卡片':''}</option>)}
           </select>
         </label>
         <p className="hint">依据原段在本机生成，跳过存疑段落。核对答案和适用条件后再加入复习，改题不会修改原稿。</p></>}
      {form&&<>
        <label>题目<textarea rows={3} maxLength={1200} value={form.question} onChange={e=>{typing(true);edit({...form,question:e.target.value})}}/></label>
        <label>参考答案<textarea rows={6} maxLength={12000} value={form.answer} onChange={e=>{typing(true);edit({...form,answer:e.target.value})}}/></label>
      </>}
    </>}
    {!editing&&tab===0&&<>
      {changed.length>0&&<p className="hint"><button className="link" onClick={()=>switchTab(2)}>{changed.length} 张卡的原段已变更</button>，核对并保存后继续复习。</p>}
      {top?<article>
       <div className="split"><span className="hint">{data.today}　·　待复习 {ready.length} 张</span>
        <button className="link" disabled={busy} onClick={()=>change('skip',top)}>明天再看</button></div>
       <div className="study-question"><Markdown value={top.question}/></div>
       {!flipped?<button className="btn primary" onClick={()=>reveal(true)}>查看参考答案</button>:<>
         <div className="study-answer"><Markdown value={top.answer}/></div>
         {source(top)}
         <p className="hint">对照答案为本次回忆评分，按钮显示下次复习时间。</p>
         <div className="study-grades">{(Object.keys(grades) as Grade[]).map(k=>
           <button className="btn" key={k} disabled={busy} onClick={()=>change(k,top)}>{grades[k]}<small>{top.intervals[k]} 天后</small></button>)}</div>
       </>}
      </article>:data.today&&<div className="study-empty">
       <h3>今天没有待复习的卡片</h3>
       <p className="hint">{cards.filter(c=>!c.paused&&!c.changed).length?'下一次复习安排在 '+cards.find(c=>!c.paused&&!c.changed)?.due:'可以从当前手记出题，也可以恢复已暂停的复习。'}</p>
       <button className="btn" onClick={()=>switchTab(1)}>从本页出题</button>
      </div>}
    </>}
    {!editing&&tab>=2&&<>
     {tab===3&&<p className="hint">按单张卡最近 5 次自评计算。至少在 3 个不同日期有评分，且「忘记了」或「吃力」占 60% 以上才列出。跳过、重置前、暂停和原段待核对的记录不参与当前判断。</p>}
     {pool.length>0&&<input type="search" placeholder="查找题目、答案或手记" value={filter} onChange={e=>search(e.target.value)}/>}
     {!shown.length&&<p>{filter?'没有相符的复习卡。':tab===3?'暂时没有达到判断条件的复习卡。':'还没有复习卡。'}</p>}
     {shown.map(c=><section key={c.id} className="study-row">
       {source(c)}
       <div className="study-title">{c.question}</div>
       <div className="hint">{c.changed&&<span className="danger">原段已变化 · </span>}{c.paused?'已暂停':c.ready?'今日到期':'复习日 '+c.due}
        {'　'}{c.enough?'近 '+c.recent+' 次中 '+c.missed+' 次吃力或忘记':'评分日期不足 3 天'}</div>
       <details><summary>答案与复习记录</summary><Markdown value={c.answer}/>
         {[...c.history].reverse().map((e,i)=><div key={i} className="hint">{e.day}　{logs[e.action]}　→　{e.due}</div>)}
       </details>
       <div className="cmds">
         <button className="link" disabled={busy} onClick={()=>startEdit(c)}>{c.changed?'核对更新':'编辑题目'}</button>
         <button className="link" disabled={busy} onClick={()=>change(c.paused?'resume':'pause',c)}>{c.paused?'恢复复习':'暂停'}</button>
         <button className="link" disabled={busy} onClick={()=>change('reset',c)}><RotateCcw size={13}/> 重置计划</button>
       </div>
     </section>)}
    </>}
   </div>
 </Modal>
}
