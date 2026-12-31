// These denote sections within the manuscript. Keep ordinary numbers (e.g. GPT-4)
// and only consume a range separator when there is a circled number on both sides.
const circled='[⓪①-⑳㉑-㉟㊱-㊿⓿⓫-⓴❶-❿➀-➉➊-➓]'
const sequence=new RegExp(circled+'(?:[\\s、,，~～–—至到-]*'+circled+')*','gu')

function plain(text:string){
  const clean=text.replace(sequence,'')
  if(clean===text)return text.trim()
  return clean.replace(/（\s*）|\(\s*\)/gu,'')
    .replace(/(?<=\p{Script=Han})\s+(?=\p{Script=Han})/gu,'')
    .replace(/\s+/gu,' ').trim()
}

export function directoryText(page:{nav:string;title:string}){
  const title=plain(page.title)
  let label=plain(page.nav)
  // Retain the author's 上/中/下 distinction when numbered short labels collapse.
  const part=title.match(/（[上中下]）/u)?.[0]
  if(label&&label!==page.nav.trim()&&part&&!label.includes(part))label+=part
  label=label||title||'未命名页'
  return {label,tooltip:title||label}
}
