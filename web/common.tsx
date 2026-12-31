import {useEffect,useRef} from 'react'
import type {ReactNode} from 'react'
import {X} from 'lucide-react'
import type {Library, Box} from './types'
export type Job={id:string;batch:string;pageId:string;title:string;message:string;status:string;box?:Box;created:string;endpoint:string;model:string;web:boolean}
export type Send={ids:string[];box?:Box;retry?:string;picked?:string[]}
export type NodeInfo={id:string;name:string;kind:'book'|'category'|'page';parentId?:string;create?:boolean}
export const kindText={book:'手记',category:'分类',page:'页'}
export const blank:Library={categories:[],books:[],topics:[]}
export function categoryPath(tree:Library,id:string){
  let s='',c=tree.categories.find(v=>v.id===id)
  while(c){s=c.name+(s?' / '+s:'');const p=c.parentId;c=tree.categories.find(v=>v.id===p)}
  return s||'我的知识库'
}
export function Cats({tree,omit}:{tree:Library;omit?:string}){
  return <><option value="">我的知识库</option>{tree.categories.filter(c=>c.id!==omit).map(c=><option value={c.id} key={c.id}>{categoryPath(tree,c.id)}</option>)}</>
}
export function Modal({title,children,close,width=650,actions}:{title:string;children:ReactNode;close:()=>void;width?:number;actions?:ReactNode}){
  const el=useRef<HTMLDialogElement>(null)
  useEffect(()=>{const d=el.current!;d.showModal();return ()=>d.close()},[])
  return <dialog className="modal" ref={el} style={{width}} aria-label={title} aria-modal="true"
    onCancel={e=>{e.preventDefault();close()}}>
    <header><h2>{title}</h2><button className="icon" aria-label="关闭" onClick={close}><X size={20}/></button></header>
    <div className="sheet">{children}</div>
    {actions&&<footer>{actions}</footer>}
  </dialog>
}
