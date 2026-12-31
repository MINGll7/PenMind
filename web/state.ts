import {useEffect,useRef,useState} from 'react'
import type {Page} from './types'
import {api,message} from './api'

export function useDraft(onSaved:(p:Page)=>void){
 const [page,display]=useState<Page|null>(null)
 const [status,label]=useState(''),[error,warn]=useState('')
 const [conflict,compare]=useState<Page>()
 const current=useRef<Page|null>(null),dirty=useRef(false),write=useRef<Promise<boolean>|null>(null)
 const timer=useRef<number>(0)
 function reset(p:Page|null){
    current.current=p;dirty.current=false;display(p);label('');warn('');compare(undefined)
 }
 function save():Promise<boolean>{
   clearTimeout(timer.current)
   if(write.current)return write.current
   if(!dirty.current||!current.current)return Promise.resolve(true)
   write.current=(async()=>{
     label('保存中…')
     try{
       while(dirty.current&&current.current){
          const local:Page=current.current
          const saved:Page=await api('/save',local)
          if(current.current===local){current.current=saved;display(saved);dirty.current=false}
          else if(current.current?.id===saved.id){
             current.current={...current.current,rev:saved.rev};display(current.current)
          }
          onSaved(saved)
       }
       label('已保存到本机');warn('');return true
     }catch(e){
       label('保存失败');warn(message(e))
       if((e as any).status===409&&current.current){
         try{compare(await api<Page>('/page/'+current.current.id))}catch{}
       }
       return false
     }finally{write.current=null}
   })()
   return write.current
 }
 function edit(p:Page){
   const next={...p,rev:current.current?.rev??p.rev}
   current.current=next;display(next);dirty.current=true;label('保存中…')
   clearTimeout(timer.current);timer.current=window.setTimeout(save,750)
 }
 useEffect(()=>{
   function unload(e:BeforeUnloadEvent){if(dirty.current){e.preventDefault();e.returnValue=''}}
   function hide(){if(document.hidden)void save()}
   window.addEventListener('beforeunload',unload);document.addEventListener('visibilitychange',hide)
   return ()=>{window.removeEventListener('beforeunload',unload);document.removeEventListener('visibilitychange',hide);clearTimeout(timer.current)}
 },[])
 return {page,current,dirty,status,error,conflict,save,edit,reset,compare}
}
