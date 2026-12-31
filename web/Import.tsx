import {useRef,useState,useEffect} from 'react'
import {UploadCloud, RotateCw, ChevronLeft, ChevronRight, X, FilePlus2, Globe2} from 'lucide-react'
import {api,message,pad} from './api'
import {Modal,Cats,type Send,type Job} from './common'
import type {Config} from './Settings'
import type {Library} from './types'

type Preview={token:string;num:number;name:string;image:string;size:number;digest:string;originalDigest?:string;rotation:number;title:string}
type UploadProps={tree:Library;cat:string;target?:string;close:()=>void;done:(ids:string[],send:boolean)=>Promise<void>}
export function Upload({tree,cat,target,close,done}:UploadProps){
  const [items,set]=useState<Preview[]>([]),[name,title]=useState(''),[dest,category]=useState(cat)
  const [append,mode]=useState(!!target),[book,pick]=useState(target||'')
  const [err,say]=useState(''),[progress,wait]=useState(''),[newCat,create]=useState(''),[parent,level]=useState(cat)
  const [zoom,enlarge]=useState<Preview>(),[over,hover]=useState(false)
  const [cfg,setCfg]=useState<Config>()
  useEffect(()=>{api<Config>('/settings').then(setCfg).catch(e=>say(message(e)))},[])
  const input=useRef<HTMLInputElement>(null),drag=useRef(0),tokens=useRef(new Set<string>())
  const books=tree.books.filter(b=>b.categoryId===dest)
  const known=new Set(tree.books.flatMap(b=>b.pages.map(p=>p.image.split('/').pop()?.split('.')[0])))
  const chosen=books.find(b=>b.id===book)
  const busy=!!progress
  function quit(){
    if(busy)return
    if(zoom){enlarge(undefined);return}
    if(items.length&&!confirm('放弃本次预览？原文件不受影响。'))return
    void api('/discard',{tokens:Array.from(tokens.current)}).catch(()=>{})
    close()
  }
  async function add(files:File[]){
    if(!files.length||busy)return
    const sizes=new Map(items.map(i=>[i.token,i.size]))
    if([...sizes.values(),...files.map(f=>f.size)].reduce((a,b)=>a+b,0)>250*1024**2){say('每批最多 250 MB，请分批上传。');return}
    files.sort((a,b)=>a.name.localeCompare(b.name,'zh-CN',{numeric:true}))
    const list=[...items],errors:string[]=[]
    for(const [i,file] of files.entries()){
      wait('正在预览 '+(i+1)+' / '+files.length)
      if(list.length>=100){errors.push('每批最多 100 页');break}
      const data=new FormData();data.append('file',file)
      try{
        const pages=await api<Preview[]>('/preview?limit='+(100-list.length),data)
        for(const p of pages){
          tokens.current.add(p.token)
          list.push({...p,rotation:0,title:p.name.replace(/\.[^.]+$/,'')+(pages.length>1?' · '+pad(p.num):'')})
        }
        set([...list])
      }catch(e){errors.push(file.name+' · '+message(e))}
    }
    if(!name&&list.length)title(files.length===1?files[0].name.replace(/\.[^.]+$/,''):'学习手记 '+new Date().toLocaleDateString('zh-CN'))
    say(errors.join('。'));wait('')
  }
  const move=(a:number,b:number)=>{const v=[...items];v.splice(b,0,...v.splice(a,1));set(v)}
  async function submit(send:boolean){
    if(!items.length||busy)return
    if(append&&!chosen){say('请选择要追加的手记');return}
    if(!append&&!name.trim()){say('请填写手记名称');return}
    if(dest==='_new'&&!newCat.trim()){say('请填写新分类名称');return}
    wait('正在保存到本机…');say('')
    try{
      let categoryId=dest
      if(dest==='_new')categoryId=(await api<{id:string}>('/manage',{action:'add',kind:'category',parentId:parent,name:newCat})).id
      const r=await api<{ids:string[]}>('/commit',{bookId:append?book:null,name,categoryId,items})
      void api('/discard',{tokens:[...tokens.current]}).catch(()=>{})
      await done(r.ids,send)
    }catch(e){say(message(e));wait('')}
  }
  return <Modal title="上传手记" width={1060} close={quit} actions={<>
    <span className="footmsg">{progress||err||'预览和保存均在本机完成。'}</span>
    <button className="btn" onClick={quit} disabled={busy}>取消</button>
    <button className="btn" disabled={busy||!items.length} onClick={()=>submit(false)}>仅存本机</button>
    <button className="btn primary" disabled={busy||!items.length} onClick={()=>submit(true)}>保存并准备解析</button>
  </>}>
    <div className="upload-grid">
      <section className={'preview-list'+(over?' over':'')} onDragOver={e=>{e.preventDefault();if(e.dataTransfer.types.includes('Files'))hover(true)}} onDragLeave={()=>hover(false)}
        onDrop={e=>{e.preventDefault();hover(false);void add(Array.from(e.dataTransfer.files))}}>
        <div className="split"><h3>本地预览 {items.length? '· '+items.length+' 页':''}</h3>
        <button className="btn" disabled={busy} onClick={()=>input.current?.click()}><FilePlus2 size={15}/>添加文件</button></div>
        <input hidden type="file" ref={input} multiple accept=".pdf,.jpg,.jpeg,.png" onChange={e=>{void add(Array.from(e.target.files||[]));e.target.value=''}}/>
        {!items.length?<button className="drop" disabled={busy} onClick={()=>input.current?.click()}>
          <UploadCloud size={42} strokeWidth={1.3}/><b>点击选择或拖入手记</b><span>PDF、JPG、PNG，支持多选</span><small>一次最多 100 页，合计不超过 250 MB</small>
        </button>:<>
          <p className="hint">拖动排序，点图片放大。移除不需要的 PDF 页后再保存。</p>
          <div className="thumbnails">{items.map((it,i)=><div key={it.image} draggable={!busy} onDragStart={e=>{drag.current=i;e.dataTransfer.setData('text/plain',String(i))}}
            onDragOver={e=>e.preventDefault()} onDrop={e=>{if(!e.dataTransfer.files.length){e.stopPropagation();e.preventDefault();move(drag.current,i)}}}>
            <button className="thumb" onClick={()=>enlarge(it)}><img draggable={false} src={it.image} style={{transform:'rotate('+it.rotation+'deg)'}}/>
            <span>{pad(i+1)}</span>{(known.has(it.digest)||known.has(it.originalDigest??'')||items.slice(0,i).some(v=>v.digest===it.digest))&&<strong>可能重复</strong>}</button>
            <div className="ellipsis" title={it.title}>{it.title}</div>
            <div className="thumbtools"><button title="左移" disabled={busy||!i} onClick={()=>move(i,i-1)}><ChevronLeft size={16}/></button>
              <button title="右移" disabled={busy||i===items.length-1} onClick={()=>move(i,i+1)}><ChevronRight size={16}/></button>
              <button title="顺时针旋转" disabled={busy} onClick={()=>set(items.map(x=>x===it?{...x,rotation:(x.rotation+90)%360}:x))}><RotateCw size={15}/></button>
              <button title="移除这一页" disabled={busy} onClick={()=>set(items.filter(x=>x!==it))}><X size={16}/></button></div>
          </div>)}</div>
        </>}
      </section>
      <section>
        <h3>保存到哪里</h3>
        <label>知识分类<select value={dest} onChange={e=>{category(e.target.value);pick('');mode(false)}}><Cats tree={tree}/><option value="_new">＋ 新建分类</option></select></label>
        {dest==='_new'&&<><label>上级目录<select value={parent} onChange={e=>level(e.target.value)}><Cats tree={tree}/></select></label><label>分类名称<input value={newCat} onChange={e=>create(e.target.value)}/></label></>}
        <div className="inline"><label className="tick"><input type="radio" checked={!append} onChange={()=>mode(false)}/>新建手记</label>
          <label className="tick"><input type="radio" checked={append} disabled={!books.length} onChange={()=>{mode(true);pick(books[0]?.id)}}/>追加到已有手记</label></div>
        {append?<label>目标手记<select value={book} onChange={e=>pick(e.target.value)}>{books.map(b=><option value={b.id} key={b.id}>{b.name} · {b.pages.length} 页</option>)}</select></label>:
          <label>手记名称<input placeholder="例如 Harness Engineering 续记" value={name} onChange={e=>title(e.target.value)}/></label>}
        {append&&chosen&&<p className="hint">将在第 {chosen.pages.length+1} 页开始追加，保留全部旧页。</p>}
        <div className="call"><b>烂笔头 · {cfg?.hasKey?'模型已配置':'可先离线录入'}</b><p>两种方式都会先保存本机草稿。选择解析后，需另行确认发送范围和费用。</p>
        <p>校对后点「确认入库」，才能在默认搜索中找到这页。草稿可从目录或搜索范围「仅草稿」查看。</p>
        {cfg&&!cfg.hasKey&&<>还未配置 API Key，可随时从「本页操作」补解析。</>}</div>
      </section>
    </div>
    {zoom&&<Modal title={zoom.title} width={830} close={()=>enlarge(undefined)}><div className="zoomed"><img src={zoom.image} style={{transform:'rotate('+zoom.rotation+'deg)'}}/></div></Modal>}
  </Modal>
}

export function Consent({send,tree,settings,close,done}:{send:Send;tree:Library;settings:(ids:string[])=>void;close:()=>void;done:()=>void}){
  const [cfg,set]=useState<Config>(),[err,say]=useState(''),[busy,wait]=useState(false)
  const [picked,select]=useState(send.picked??send.ids.slice(0,100))
  const batch=useRef(crypto.randomUUID())
  useEffect(()=>{api<Config>('/settings').then(set).catch(e=>say(message(e)))},[])
  const pages=tree.books.flatMap(b=>b.pages.map((p,i)=>({...p,book:b.name,number:i+1})).filter(p=>send.ids.includes(p.id)))
  const selected=pages.filter(p=>picked.includes(p.id))
  async function start(){
    if(!cfg||!selected.length||busy)return
    wait(true)
    try{await api('/jobs',{box:send.box,retry:send.retry,ids:selected.map(p=>p.id),
      images:selected.map(p=>p.image),batch:batch.current,confirmed:true,fingerprint:cfg.fingerprint});done()}
    catch(e){say(message(e));wait(false)}
  }
  return <Modal title="确认发送范围" width={665} close={()=>{if(!busy)close()}} actions={<>
    <span className="footmsg">{err}</span><button className="btn" disabled={busy} onClick={close}>仅存本机</button>
    <button className="btn" disabled={busy} onClick={()=>settings(picked)}>模型设置</button>
    {cfg?.hasKey&&<button className="btn primary" disabled={busy||!selected.length} onClick={start}>确认发送{send.box?'选区':selected.length+' 页'}</button>}
  </>}>
    {cfg&&<><div className="split"><h3>{cfg.provider}</h3><b>{cfg.model}</b></div><p>{cfg.endpoint}/responses</p>
      {pages.length>1&&<div className="split"><span className="hint">勾选要解析的页 · 最多 100 页</span><button className="link" disabled={busy} onClick={()=>select(picked.length?[]:pages.slice(0,100).map(p=>p.id))}>{picked.length?'清空选择':'选择前 '+Math.min(pages.length,100)+' 页'}</button></div>}
      <div className="consent-pages">{pages.map(p=><figure key={p.id} title={p.book+' / '+p.title}>
        <label><div><img src={p.image} loading="lazy"/>{send.box&&<i style={{left:send.box.x*100+'%',top:send.box.y*100+'%',width:send.box.w*100+'%',height:send.box.h*100+'%'}}/>}</div>
        {pages.length>1&&<span><input type="checkbox" disabled={busy||(!picked.includes(p.id)&&picked.length>=100)} checked={picked.includes(p.id)} onChange={e=>select(e.target.checked?[...picked,p.id]:picked.filter(id=>id!==p.id))}/> 第 {p.number} 页</span>}</label>
        <figcaption>{p.nav}</figcaption></figure>)}</div>
      <p>发送{send.box?'框内笔迹':'所选 '+selected.length+' 页的图片'}、原页码与解析要求。其他手记、编辑历史和个人补记不会随请求发送。</p>
      <div className="call"><b><Globe2 size={16}/> 自动联网核实已{cfg.web?'开启':'关闭'}</b>
        {cfg.web&&<p>模型提炼的公开知识问题将单独发送给该服务的联网工具，每页最多核对 3 个问题。检索不附带原图。若含私人信息，可先关闭联网或仅存本机。</p>}
        API 调用{cfg.web?'与联网检索':''}可能计费，当前总价未知。服务商可能按其政策保留部分请求数据。
      </div>
      {!cfg.hasKey&&<p className="danger">尚未配置 API Key。请先在模型设置中保存密钥，关闭设置后回到这里。</p>}
      {send.retry&&<p className="danger">这是重新发送，先前的请求可能已产生费用。</p>}</>}
  </Modal>
}

export function Tasks({jobs,tree,close,open,send,refresh,review,changed}:{jobs:Job[];tree:Library;close:()=>void;open:(id:string)=>void;send:(s:Send)=>void;refresh:()=>void;review:(job:Job)=>void;changed:(count:number)=>void}){
  const [err,say]=useState('')
  const active=jobs.filter(j=>['queued','running'].includes(j.status))
  const groups=Array.from(new Set(jobs.map(j=>j.batch)))
  const act=async(ids:string[],action:string)=>{
    try{for(const id of ids)await api('/job/'+id,{action});refresh()}catch(e){say(message(e))}
  }
  async function publish(ids:string[]){
    if(!confirm('将本批已完成的 '+ids.length+' 页草稿一起加入知识库？\n\n请先对照原稿校对。入库后可通过默认搜索找到这些页面，也能关联、复习和继续编辑。取消后草稿仍保存在本机。'))return
    try{await api('/publish',{ids});changed(ids.length)}catch(e){say(message(e))}
  }
  return <Modal title="解析任务" close={close} width={850} actions={<><span className="footmsg">{err||'取消后停止后续请求，已发送的部分可能计费。'}</span><button className="btn" onClick={close}>返回阅读</button></>}>
    <div className="split"><h3>{active.length?'正在处理 '+active.length+' 页':'当前没有运行中的任务'}</h3>
      {active.length>0&&<button className="btn" onClick={()=>act(active.map(j=>j.id),'cancel')}>取消全部运行任务</button>}</div>
    {!jobs.length&&<p>上传手记后，在确认发送前可检查服务商和图片范围。已完成的草稿会保留在原目录中。</p>}
    {jobs.some(j=>j.status==='done'&&tree.books.some(b=>b.pages.some(p=>p.id===j.pageId&&p.draft)))&&
      <p className="call">解析完成后会先保存草稿。点「打开原页」逐页校对，可单页确认入库，也可按批次入库。入库后即可在默认搜索中找到。</p>}
    {groups.map(batch=>{
      const rows=jobs.filter(j=>j.batch===batch).reverse()
      const drafts=rows.filter(j=>j.status==='done'&&tree.books.some(b=>b.pages.some(p=>p.id===j.pageId&&p.draft)))
      return <section key={batch} className="taskgroup"><div className="split"><span>{rows[0].created.replace('T',' ')}　{rows[0].model}　·　完成 {rows.filter(j=>['review','done','rejected'].includes(j.status)).length} / {rows.length}</span>
        {drafts.length>0&&<button className="link" onClick={()=>publish(drafts.map(j=>j.pageId))}>确认 {drafts.length} 页草稿入库</button>}</div>
        {rows.map(j=><div key={j.id} className="listline"><div><b>{j.title} {j.box?' · 局部':''}</b><div className={['failed','unknown'].includes(j.status)?'danger':'hint'}>{j.status==='retried'?'已重新提交':j.message}</div></div>
          <div className="cmds">
            {j.status==='review'&&<><button className="btn" onClick={()=>act([j.id],'reject')}>忽略建议</button><button className="btn primary" onClick={()=>review(j)}>对比建议</button></>}
            {j.status==='queued'&&<button className="btn" onClick={()=>act([j.id],'pause')}>暂停</button>}
            {j.status==='paused'&&<button className="btn" onClick={()=>act([j.id],'resume')}>继续</button>}
            {['running','queued','paused'].includes(j.status)&&<button className="btn" onClick={()=>act([j.id],'cancel')}>取消</button>}
            {['cancelled','failed','unknown'].includes(j.status)&&<button className="btn" onClick={()=>send({ids:[j.pageId],box:j.box,retry:j.id})}>重新发送</button>}
            <button className="link" onClick={()=>open(j.pageId)}>打开原页</button>
          </div>
        </div>)}</section>})}
  </Modal>
}
