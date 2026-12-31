import {ShieldCheck} from 'lucide-react'
import {Modal} from './common'
import './about.css'

export default function About({close}:{close:()=>void}){
  return <Modal title="产品说明" width={700} close={close}>
    <article className="pen-guide">
      <header>
        <img src="/pen.svg" width={56} height={70} alt="戴眼镜的铅笔，AI 助手烂笔头"/>
        <div>
          <h3>笔记性 <small>PenMind</small></h3>
          <p>把你的笔记，变成你的记性。</p>
        </div>
        <blockquote>
          古人说，好记性不如烂笔头。<br/>
          我们想做的，是让烂笔头拥有好记性。
        </blockquote>
      </header>
      <ol>
        <li>
          <strong>上传手记</strong>
          <p>导入 PDF 或图片，选好分类、排好页序。可以新建手记，也可以追加到已有手记。选「仅存本机」即可先存草稿，稍后再解析。</p>
        </li>
        <li>
          <strong>对照校订</strong>
          <p>烂笔头按原稿顺序整理，把校正和补充写在批注里。点击原稿标记或文字段落可相互定位。修改和个人补记会自动保存在本机。</p>
        </li>
        <li>
          <strong>确认入库</strong>
          <p>草稿可从目录打开，搜索时选「仅草稿」就能找到。校对后点「确认入库」，这页才会进入默认搜索，也可以用来串读和复习。</p>
        </li>
      </ol>
      <section>
        <h4><ShieldCheck size={17}/>本地保存与联网范围</h4>
        <p>阅读、编辑、搜索和复习都在本机完成，无需 API Key。</p>
        <p>确认发送后，模型服务商会收到所选页图或选区、页码和解析要求。开启「自动联网核实知识」后，检索工具还会收到提炼出的知识问题，检索时不附原图。</p>
        <p>知识库问答需另行确认，只发送问题、所选摘录和匿名编号。模型调用和检索可能计费。</p>
      </section>
      <footer>笔记性 · 桌面个人版 0.1</footer>
    </article>
  </Modal>
}
