"""Opt-in end-to-end public source -> local Qwen -> DOCX -> optional signed WPS.
Only public example.com and generated sample document, no AI-account calls.
"""
import argparse,tempfile,time
from pathlib import Path
import agent,mission_local,office_local,app_catalog,app_actions

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--open-editor",action="store_true",help="Open only this temporary sample in WPS")
    args=parser.parse_args()
    root=Path(tempfile.mkdtemp(prefix="ZDesk-Mission-QA-"))
    dest=root/"ZDesk-QA-示例域名.docx"
    goal="打开WPS，写一篇关于示例域名如何用于软件教学的500字文章，参考 https://example.com，保存到 "+str(dest)
    plan=mission_local.compile_request(goal,default_root=root)
    def open_doc(name,path,cancelled):
        if not args.open_editor:return "本次基准未打开编辑器（未选择 --open-editor）"
        result=app_catalog.open_document_in(name,path,cancelled)
        editor=app_catalog.document_app(name)
        end=time.monotonic()+15
        while editor and time.monotonic()<end:
            window=app_actions.document_window(path,editor)
            if window:return "已确认 WPS 可见窗口："+window[1]
            time.sleep(.4)
        return result
    started=time.perf_counter()
    outcome=mission_local.run(plan,lambda p,s,sh:agent.ask_workflow_content(p,s,sh,max_predict=1400),open_doc,lambda *a:None,print)
    artifact=outcome["artifact"]
    assert artifact["verified"] and dest.is_file() and outcome["sources"]
    print("真实文档字数:",artifact["char_count"],"目标:",artifact["target_count"],"达标:",artifact["length_met"])
    print("来源:",outcome["sources"],"编辑器:",outcome["opened"])
    print("用时:",round(time.perf_counter()-started,2),"秒","验收文件:",dest)
if __name__=="__main__":main()
