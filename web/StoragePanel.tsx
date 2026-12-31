import {useEffect,useState} from 'react'
import {Archive, FolderOpen, History, Trash2} from 'lucide-react'
import {api,message} from './api'
import {backup,restore} from './downloads'
import './storage.css'

type Point={id:string;time:string;label:string;bytes:number}
type StorageInfo={path:string;bytes:number;points:Point[]}
type Props={busy:boolean;wait:(active:boolean)=>void;say:(text:string)=>void}

function size(bytes:number){
  if(bytes>=1024**3)return (bytes/1024**3).toFixed(2)+' GB'
  return bytes>=1024**2?(bytes/1024**2).toFixed(1)+' MB':Math.ceil(bytes/1024)+' KB'
}

export default function StoragePanel({busy,wait,say}:Props){
  const [storage,store]=useState<StorageInfo>()
  const [editing,edit]=useState(false),[dest,write]=useState(''),[error,warn]=useState('')
  const [file,chooseFile]=useState<File>(),[digest,checksum]=useState('')
  useEffect(()=>{
    const controller=new AbortController()
    api<StorageInfo>('/storage',undefined,controller.signal).then(store)
      .catch(e=>{if(!controller.signal.aborted)warn(message(e))})
    return ()=>controller.abort()
  },[])
  if(!storage)return <p role="status">{error||'正在读取知识库位置和恢复点…'}</p>
  const {path,points}=storage
  const target=dest.trim().replace(/^"(.*)"$/,'$1').replace(/\//g,'\\')
  const changed=target&&target.replace(/\\+$/,'').toLowerCase()!==path.toLowerCase()

  async function run(progress:string,task:()=>Promise<string>,inline=false){
    if(busy)return
    wait(true);say(progress);warn('')
    try{say(await task())}
    catch(e){
      if(inline){say('');warn(message(e))}else say(message(e))
      // Another window may already have changed the active library or the list.
      await api<StorageInfo>('/storage').then(store).catch(()=>{})
    }finally{wait(false)}
  }
  function choose(){
    run('请在系统窗口中选择空文件夹…',async()=>{
      const res=await api<{path:string}>('/storage/choose',{})
      if(res.path)write(res.path.replace(/\//g,'\\'))
      return ''
    },true)
  }
  function move(){
    if(!changed||!confirm('确认迁移本机知识库？\n\n当前位置\n'+path+'\n\n新位置\n'+target+
      '\n\n请先保存编辑并关闭其他笔记性窗口。校验完成后立即切换，原目录保留副本，之后的更改只写入新位置。'))return
    run('正在复制并校验知识库，请勿退出…',async()=>{
      const next=await api<StorageInfo>('/storage/move',{source:path,path:target,confirmed:true})
      store(next);edit(false);write('')
      return '已切换到新位置，下次启动会继续使用。原目录已保留，不再同步。'
    },true)
  }
  function point(p?:Point){
    if(p&&!confirm('恢复到 '+p.time+' 的「'+p.label+'」？\n手记、分类和任务将回退。系统会先保存当前版本，请先关闭其他编辑窗口。'))return
    run(p?'正在恢复…':'正在创建恢复点…',async()=>{
      store(await api<StorageInfo>('/snapshot',{id:p?.id,source:path}))
      if(p)location.reload()
      return p?'已恢复，正在重新加载…':'恢复点已创建'
    })
  }
  function remove(p:Point){
    const last=points.length===1?'这是最后一个恢复点。':''
    if(!confirm('永久删除「'+p.label+'」？\n'+p.time+'\n\n'+last+
      '删除后无法再回到这个版本。仅此恢复点使用的原稿也会清理。当前笔记和其他恢复点不受影响。'))return
    run('正在核对原稿引用并删除恢复点…',async()=>{
      const result=await api<StorageInfo&{removedFiles:number;failedFiles:number}>('/snapshot/delete',
        {id:p.id,source:path,confirmed:true})
      store(result)
      if(result.failedFiles)return '恢复点已删除，另有 '+result.failedFiles+' 个未引用的附件未能清理。'
      return '恢复点已删除'+(result.removedFiles?'，已清理 '+result.removedFiles+' 个未引用的附件。':'。')
    })
  }
  function archive(load:boolean){
    if(load&&(!file||!confirm('从可信备份替换当前知识库？请先关闭其他窗口。恢复前将保留现库副本。恢复后需重新填写密钥。')))return
    run(load?'正在校验备份…':'正在打包原件与知识库…',async()=>{
      if(!load)return '已生成备份，请妥善保管。SHA-256 为 '+await backup()
      await restore(file!,digest)
      return '已恢复，正在重新加载…'
    })
  }

  return <div className="storage-panel" aria-busy={busy}>
    <section>
      <div className="split">
        <h3><FolderOpen size={18}/>本机知识库 <small>{size(storage.bytes)}</small></h3>
        {!editing&&<button className="btn" disabled={busy} onClick={()=>{edit(true);write('');say('')}}>更改位置</button>}
      </div>
      <div className="storage-path">{path}</div>
      {editing&&<div className="storage-edit">
        <label htmlFor="library-dest">新知识库位置</label>
        <div className="inline">
          <input id="library-dest" autoFocus disabled={busy} value={dest} placeholder="例如 D:\学习资料\笔记性"
            onChange={e=>{write(e.target.value);warn('')}} aria-describedby="move-help"/>
          <button className="btn" disabled={busy} onClick={choose}>选择文件夹</button>
        </div>
        {error&&<div role="alert" className="danger">{error}</div>}
        <p id="move-help" className="hint">请选择本机空文件夹，或输入新文件夹的完整路径。笔记、原稿、恢复点、任务和模型设置（含加密密钥）会一并复制。校验通过后立即切换，原目录保留副本，不再同步。</p>
        <div className="cmds">
          <button className="btn primary" disabled={busy||!changed} onClick={move}>迁移并切换</button>
          <button className="btn" disabled={busy} onClick={()=>{edit(false);warn('');say('')}}>取消</button>
        </div>
      </div>}
    </section>
    <section>
      <div className="split">
        <h3><Archive size={18}/>完整备份</h3>
        <button className="btn" disabled={busy} onClick={()=>archive(false)}>下载完整备份</button>
      </div>
      <p className="hint">包含原件、手记、历史、回收站、复习记录和用量，不含密钥与本机恢复点。ZIP 未加密，请妥善保管。</p>
      <details>
        <summary>从备份 ZIP 恢复</summary>
        <p className="hint">只选择自己保存的可信备份。默认核对文件名中的摘要，可用独立保存的 SHA-256 复核。恢复前的副本保留在本地 rollback 目录。</p>
        <input type="file" accept=".zip" disabled={busy} onChange={e=>{const f=e.target.files?.[0];chooseFile(f);checksum(f?.name.match(/([0-9a-f]{64})/i)?.[0]||'')}}/>
        <label>整包 SHA-256<input disabled={busy} value={digest} onChange={e=>checksum(e.target.value)} placeholder="可选，64 位摘要"/></label>
        <button className="btn" disabled={!file||busy} onClick={()=>archive(true)}>校验并恢复</button>
      </details>
    </section>
    <section>
      <div className="split">
        <h3><History size={18}/>本机恢复点 <small>{points.length} 个</small></h3>
        <button className="btn primary" disabled={busy} onClick={()=>point()}>创建恢复点</button>
      </div>
      <p className="hint">可回退手记、历史、分类和任务。原稿与当前库共用，大小仅计恢复点本身。模型配置、密钥与用量保持不变。</p>
      {!points.length&&<div className="storage-empty">还没有恢复点。建议在批量编辑前创建一个。</div>}
      {points.map(p=><div className="storage-point" key={p.id}>
        <time>{p.time}</time><span>{p.label}</span><small>{size(p.bytes)}</small>
        <button className="btn" disabled={busy} onClick={()=>point(p)}>恢复此版本</button>
        <button className="danger" disabled={busy} title={'删除 '+p.time+' 的恢复点'} onClick={()=>remove(p)}><Trash2 size={15}/>删除</button>
      </div>)}
    </section>
  </div>
}
