import {lazy, Suspense, useEffect, useState} from 'react'
import {api, day, message} from './api'
import {Modal} from './common'
import type {Library} from './types'

const StoragePanel=lazy(()=>import('./StoragePanel'))
type Rate='input'|'cached'|'output'|'search'
export type Config={provider:string; endpoint:string;model:string;prompt:string;defaultPrompt:string;web:boolean;concurrency:number;hasKey:boolean;fingerprint:string;prices:Record<Rate,number|null>;prompts:{time:string;prompt:string}[]}
type Usage={time:string;model:string;page_id:string;input:number;cached:number;output:number;searches:number;cost:number|null;status:string}
const labels:Record<Rate,string>={input:'输入 / 百万',cached:'缓存 / 百万',output:'输出 / 百万',search:'检索 / 次'}
const tabs=['模型与解析','系统提示词','用量与计费','数据与恢复']
export default function Settings({close,tree}:{close:()=>void;tree:Library}){
  const [tab,select]=useState(0),[cfg,set]=useState<Config>(),[key,setKey]=useState<string>()
  const [usage,meter]=useState<Usage[]>([])
  const [busy,wait]=useState(false),[msg,say]=useState(''),[dirty,change]=useState(false)
  const fail=(e:unknown)=>say(message(e))
  useEffect(()=>{api<Config>('/settings').then(set).catch(fail)},[])
  useEffect(()=>{if(tab===2)api<{rows:Usage[]}>('/usage').then(r=>meter(r.rows)).catch(fail)},[tab])
  function edit(p:Partial<Config>){set({...cfg!,...p});change(true);say('')}
  async function save(test=false){
    if(!cfg||busy)return
    if(test&&!confirm('将保存设置并向 '+cfg.endpoint+' 发送一张随机数字测试图，可能产生 API 费用。不会发送手记。'))return
    wait(true);say('')
    try{
      const {defaultPrompt,prompts,hasKey,...rest}=cfg
      const saved=await api<Config>('/settings',{...rest,key})
      set(saved);setKey(undefined);change(false)
      say(test?'正在测试读图与结构化输出…':'设置已保存')
      if(test)say((await api<{message:string}>('/test',{})).message)
    }catch(e){fail(e)}finally{wait(false)}
  }
  function exit(){if(!busy&&(!dirty||confirm('有尚未保存的设置，确定放弃吗？')))close()}
  async function quit(){
    const warning=dirty?'尚未保存的设置将丢失。':''
    if(busy||!confirm(warning+'退出本地服务？尚未完成的请求可能仍会计费，重启后请检查任务。'))return
    wait(true)
    try{
      await api('/quit',{})
      document.body.replaceChildren('笔记性已退出。下次请双击「启动笔记性」。')
    }catch(e){fail(e);wait(false)}
  }
  return <Modal title="设置" close={exit} width={805} actions={<>
    {tab===3&&<button className="btn danger" disabled={busy} onClick={quit}>退出本地服务</button>}
    <span role="status" className="footmsg">{msg||(tab===3?'关闭浏览器标签页后，本地服务仍可继续处理任务。':'')}</span>
    <button className="btn" disabled={busy} onClick={exit}>关闭</button>
    {tab<3&&<button className="btn primary" disabled={busy||!cfg} onClick={()=>save()}>保存设置</button>}
  </>}>
    <div className="tabs">{tabs.map((s,i)=><button key={s} disabled={busy} className={i===tab?'current':''} onClick={()=>{select(i);say('')}}>{s}</button>)}</div>
    {cfg&&tab===0&&<>
      <div className="grid2">
        <label>模型服务商<select value={cfg.provider} onChange={e=>{setKey(undefined);edit({provider:e.target.value,endpoint:e.target.value==='OpenAI'?'https://api.openai.com/v1':''})}}>
          <option>OpenAI</option><option value="OpenAI-compatible">OpenAI 兼容服务 · Responses</option></select></label>
        <label>API 地址<input type="url" readOnly={cfg.provider==='OpenAI'} placeholder="https://…/v1" value={cfg.endpoint} onChange={e=>{setKey(undefined);edit({endpoint:e.target.value})}}/></label>
        <label>模型名称<input list="models" value={cfg.model} onChange={e=>edit({model:e.target.value})}/><datalist id="models"><option>gpt-5.4-mini</option><option>gpt-5.4</option><option>gpt-4.1</option></datalist></label>
        <label>同时解析页数<select value={cfg.concurrency} onChange={e=>edit({concurrency:+e.target.value})}>{[1,2,3,4].map(n=><option key={n}>{n}</option>)}</select></label>
      </div>
      <div className="inline"><label style={{flex:1}}>API Key<input autoComplete="new-password" type="password" value={key??''} placeholder={key===''?'保存时清除密钥':cfg.hasKey?'已设置，留空保持原密钥':'在本机输入服务商密钥'} onChange={e=>{change(true);setKey(e.target.value||undefined)}}/></label>
      {cfg.hasKey&&<button className="btn" onClick={()=>{change(true);setKey('')}}>清除密钥</button>}
      <button className="btn" disabled={busy} onClick={()=>save(true)}>保存并测试连接</button></div>
      <p className="hint">由 Windows 当前用户加密保存。更换服务商或地址后需重新填写。未配置也可使用本地知识库。</p>
      <div className="call"><label className="tick"><input type="checkbox" checked={cfg.web} onChange={e=>edit({web:e.target.checked})}/>自动联网核实知识</label>
        针对公开知识点单独检索，优先核对校正，每页最多 3 个问题。检索可能另行计费。仅把工具返回的可追溯出处列作联网依据，未找到证据时保留待核实标记。</div>
    </>}
    {cfg&&tab===1&&<>
      <div className="inline"><label style={{flex:1}}>烂笔头 · 解析要求<select value="" onChange={e=>{if(e.target.value)edit({prompt:cfg.prompts[+e.target.value].prompt})}}>
        <option value="">从历史版本载入…</option>{cfg.prompts.map((p,i)=><option key={i} value={i}>{day(p.time)}</option>)}</select></label>
        <button className="btn" onClick={()=>edit({prompt:cfg.defaultPrompt})}>载入默认</button></div>
      <textarea className="prompt" value={cfg.prompt} onChange={e=>edit({prompt:e.target.value})}/>
      <p className="hint">保存会创建新版本。当前任务的配置发生变化后，需要重新确认发送范围。</p></>}
    {cfg&&tab===2&&<>
      <div className="rates">{(Object.keys(labels) as Rate[]).map(k=><label key={k}>{labels[k]}<input type="number" min={0} step="any" placeholder="费用未知" value={cfg.prices[k]??''} onChange={e=>edit({prices:{...cfg.prices,[k]:e.target.value===''?null:+e.target.value}})}/></label>)}</div>
      <p className="hint">以美元估算，使用发起请求时的费率。预置价格可能变化，以服务商账单为准。</p>
      <div className="call">{usage.length} 次调用　·　已记录 {usage.reduce((n,u)=>n+u.input+u.output,0).toLocaleString()} Tokens　·　可计算部分 $ {usage.reduce((s,u)=>s+(u.cost??0),0).toFixed(5)}</div>
      {!!usage.length&&<table><thead><tr>{['时间 / 模型','页面与状态','输入','缓存','输出','搜索','费用 $'].map(s=><th key={s}>{s}</th>)}</tr></thead><tbody>{usage.map((u,i)=><tr key={i}><td>{day(u.time)}<br/>{u.model}</td><td>{tree.books.flatMap(b=>b.pages).find(p=>p.id===u.page_id)?.nav}<br/>{u.status}</td><td>{u.input}</td><td>{u.cached}</td><td>{u.output}</td><td>{u.searches}</td><td>{u.cost?.toFixed(5)??'未知'}</td></tr>)}</tbody></table>}
    </>}
    {tab===3&&<Suspense fallback={<p role="status">正在打开数据与恢复…</p>}>
      <StoragePanel busy={busy} wait={wait} say={say}/>
    </Suspense>}
  </Modal>
}
