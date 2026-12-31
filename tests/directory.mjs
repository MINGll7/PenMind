import test from 'node:test'
import assert from 'node:assert/strict'
import {directoryText} from '../web/directory.ts'

test('clean ranges and inline circled numbers only in the page directory',()=>{
  const page={nav:'上线 ④ 与 Agent 卡死',title:'从 Demo 到上线 ④ · 安全层'}
  assert.deepEqual(directoryText(page),{label:'上线与 Agent 卡死',tooltip:'从 Demo 到上线 · 安全层'})
  assert.equal(page.nav,'上线 ④ 与 Agent 卡死')
  assert.equal(directoryText({nav:'评测 ⑤–⑦ 与安全',title:''}).label,'评测与安全')
  assert.equal(directoryText({nav:'从 Demo 到上线 ① – ③',title:''}).label,'从 Demo 到上线')
})

test('preserve explicit section names from the page title',()=>{
  assert.equal(directoryText({nav:'Workflow ①②',title:'五种工作流（上）'}).label,'Workflow（上）')
  assert.equal(directoryText({nav:'Workflow ③④⑤',title:'五种工作流（下）· 并行、编排与评估'}).label,'Workflow（下）')
  assert.equal(directoryText({nav:'自定义目录名',title:'五种工作流（下）'}).label,'自定义目录名')
})

test('preserve technical numbers, meaningful punctuation, and a usable fallback',()=>{
  const text='GPT-4o、Top-5 与 3.5% · 2025–2026'
  assert.equal(directoryText({nav:text,title:'模型'}).label,text)
  assert.equal(directoryText({nav:'（❶～❸）',title:'② KV Cache'}).label,'KV Cache')
  assert.equal(directoryText({nav:'①',title:'②'}).label,'未命名页')
})
