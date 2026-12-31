export type Box={x:number;y:number;w:number;h:number}
export type Ref={title:string;url:string}
export type Annotation={kind:'校正'|'补充'|'细化'|'出处';text:string;refs:Ref[];evidence?:string}
export type Block={id:string;title:string;body:string;transcript?:string|null;annotations:Annotation[];regions:Box[];personal:string;tags:string[];edited?:boolean;origin?:string;warnings?:string[];marks?:string[]}
export type Link={pageId:string;blockId:string;label:string;kind?:string}
export type PageSummary={id:string;title:string;nav:string;draft:boolean;image:string;sourcePage:number}
export type Page=PageSummary & {bookId:string;rev:number;blocks:Block[];links:Link[];personal:string;origin:string;warnings?:string[]}
export type Book={id:string;name:string;categoryId:string;pages:PageSummary[]}
export type Category={id:string;parentId:string;name:string}
export type Topic={id:number;name:string;intro:string;items:Link[]}
export type Library={categories:Category[];books:Book[];topics:Topic[]}
export type Hit=Link & {snippet:string;field:string}
export type Candidate=Pick<Page,'title'|'nav'|'blocks'|'warnings'>
export type ReaderProps={
 page:Page;book:Book; selected:string; query:string; saveStatus:string;
 onSelect:(id:string)=>void; onChange:(page:Page)=>void;
 onGo:(pageId:string,blockId?:string)=>void; onHistory:()=>void;
 onParse:(box?:Box)=>void; onPublish:()=>void; onToggleNav:()=>void; onFlush?:()=>void; onLinks?:()=>void;
}
export type DiffProps={page:Page;candidate:Candidate;baseline?:Candidate;box?:Box;onApply:(merged:Page,baseline?:Candidate)=>void;onClose:()=>void}
