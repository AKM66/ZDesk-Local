"""Long compound plans against isolated real E-drive fixture files."""
import hashlib
import json
import re
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from xml.etree import ElementTree as ET
import zipfile

import compound_local as compound
import file_permissions as permissions
import office_local as office
from benchmark_acceptance_local import fixture_root


def file_sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def docx_text(path):
    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
        root=ET.fromstring(archive.read("word/document.xml"))
    ns="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    return "\n".join("".join(t.text or "" for t in p.iter(ns+"t")) for p in root.iter(ns+"p"))


class ModelSubstitute:
    """Capture every input row; produce one actual-ID evidence section per row."""
    def __init__(self):
        self.calls=[];self.raw={};self.groups=[];self.final_calls=0
    def __call__(self,request,source,sheet):
        assert not sheet and len(source)<=compound.MAX_SOURCE
        rows=json.loads(source);ids=[row["id"] for row in rows]
        self.calls.append(ids)
        if ids[0].startswith("s"):
            for row in rows:
                # Store the exact evidence passed on successful leaf calls.
                assert row["id"] not in self.raw
                self.raw[row["id"]]=row["evidence"]
        sectioned="本次为独立阶段" in request
        if sectioned:
            self.groups.append(ids)
            text="\n".join("【"+row["id"]+"】"+(row["evidence"][:14].replace("\n"," ") or "空内容")
                         +"；证据末尾="+row["evidence"][-15:].replace("\n"," ") for row in rows)
        else:
            self.final_calls+=1
            text="已根据各组实际资料汇总，逐项内容参见分段来源整理。"
        return json.dumps({"text":text,"sources":ids},ensure_ascii=False)


class LongCompoundTests(unittest.TestCase):
    def test_sixteen_actual_calculation_steps_no_seventeen_or_partial(self):
        with fixture_root() as root,permissions.strict_tests():
            dest=root/"sum.txt"
            clauses=["计算 "+str(i)+"乘3" for i in range(1,16)]+[f'保存到 "{dest}"']
            goal="；".join(clauses)
            plan=compound.compile_request(goal)
            self.assertEqual(len(plan.steps),16)
            self.assertEqual(plan.steps[-1].after,tuple("s"+str(i) for i in range(1,16)))
            self.assertIsNone(compound.compile_request("；".join(clauses[:-1]+["计算 16乘3",clauses[-1]])))
            self.assertIsNone(compound.compile_request("；".join(clauses[:-1]+["删除文件",clauses[-1]])))
            model=Mock()
            with permissions.using(permissions.grant_after_confirmation([permissions.intent(dest)])):
                res=compound.run(plan,model)
            model.assert_not_called()
            self.assertTrue(res.completed,res.message)
            self.assertEqual(len(res.trace),16)
            body=dest.read_text(encoding="utf-8")
            for i in range(1,16):
                self.assertIn(f"{i}*3 = {i*3}",body)

    def test_model_verbatim_segmentation_sixteen(self):
        # Model fallback must still match every source character; a missing
        # step or added operand must fail, even near the higher limit.
        clauses=["计算 "+str(i)+"+2" for i in range(1,17)]
        goal="，另外帮我".join(clauses)
        self.assertIsNone(compound.compile_request(goal))
        p=compound.validate_model_plan(goal,clauses)
        self.assertIsNotNone(p);self.assertEqual(len(p.steps),16)
        self.assertIsNone(compound.validate_model_plan(goal,clauses[:-1]))
        self.assertIsNone(compound.validate_model_plan(goal,clauses[:-1]+["计算 16+3"]))
        model=Mock(return_value=json.dumps({"commands":clauses},ensure_ascii=False))
        self.assertIsNotNone(compound.model_plan(goal,model));model.assert_called_once()
        self.assertIn("2到16",model.call_args.args[0])

    def test_long_sources_exact_chunk_coverage_and_real_output(self):
        with fixture_root() as root,permissions.strict_tests():
            sources=[];raws={};before={};clauses=[]
            for i in range(1,13):
                source=root/("资料-%02d.txt"%i)
                # Include quotes, backslashes, line breaks and Unicode to
                # exercise JSON-encoded length rather than a naive char cap.
                body=("资料%d 起点\n"%i)+("A\\\"汉字\n"*(1450 if i<=2 else 35))+("结尾标记%d"%i)
                source.write_bytes(body.encode("utf-8"))
                sources.append(source);before[source]=file_sha(source)
                supplied=source.as_posix()
                raws["s"+str(i)]="文件 "+supplied+"\n"+body
                clauses.append(f'读取文件 "{supplied}"')
            dest=root/"result.docx"
            clauses+=["计算 7乘9","计算 12+34","整理所有资料重点",f'保存到 "{dest.as_posix()}"']
            plan=compound.compile_request("；".join(clauses))
            self.assertIsNotNone(plan);self.assertEqual(len(plan.steps),16)
            raws["s13"]="本地核算：7*9 = 63"
            raws["s14"]="本地核算：12+34 = 46"
            model=ModelSubstitute();progress=[]
            with permissions.using(permissions.grant_after_confirmation([permissions.intent(dest)])),patch.object(
                    office,"write_new",wraps=office.write_new) as writer:
                out=compound.run(plan,model,progress.append)
                writer.assert_called_once()
            self.assertTrue(out.completed,out.message)
            self.assertEqual(len(out.trace),16)
            # Every original real source reassembles byte-for-character from
            # successful model inputs. Check exact final tails, not self-report.
            for sid,original in raws.items():
                if sid in model.raw:actual=model.raw[sid]
                else:
                    ids=[a for a in model.raw if a.startswith(sid+".p")]
                    ids.sort(key=lambda a:int(a.split(".p")[1]))
                    self.assertGreater(len(ids),1)
                    actual="".join(model.raw[a] for a in ids)
                self.assertEqual(actual,original,sid)
            independent=docx_text(dest)
            self.assertIn("真实来源分段覆盖（程序核验）",independent)
            for row_id in model.raw:self.assertIn("【"+row_id+"】",independent)
            for sid in raws:self.assertIn(sid+"：",independent)
            self.assertEqual(office.read_data(dest)["text"],independent)
            self.assertTrue(all(file_sha(s)==before[s] for s in sources))
            self.assertGreater(len(model.groups),1)
            self.assertEqual(model.final_calls,1)
            self.assertTrue(any("分阶段整理" in x for x in progress))
            self.assertEqual(out.outputs,(str(dest),))

    def test_recursive_group_merge_retains_all_original_sections(self):
        with fixture_root() as root,permissions.strict_tests():
            sources=[]
            for i in range(13):
                p=root/f"leaf{i}.txt";p.write_text(f"第{i}份资料 "+("内容"*2000),encoding="utf-8");sources.append(p)
            dest=root/"merge.md"
            plan=compound.compile_request("；".join([f'读取文件 "{s}"' for s in sources]+["整理所有资料",f'保存到 "{dest}"']))
            self.assertIsNotNone(plan)
            ids_seen=[];progress=[]
            def model(req,source,sheet):
                ids=[r["id"] for r in json.loads(source)]
                ids_seen.append(ids)
                if "本次为独立阶段" in req:
                    # Leaf summaries deliberately fill enough context to
                    # require a second, separately ID-validated reduction.
                    text="".join("【"+sid+"】"+("资料提炼"*110 if sid.startswith("s") else "已整理组资料")
                                 for sid in ids)
                else:text="全组综合结果"
                return json.dumps({"text":text,"sources":ids},ensure_ascii=False)
            with permissions.using(permissions.grant_after_confirmation([permissions.intent(dest)])):
                result=compound.run(plan,model,progress.append)
            self.assertTrue(result.completed,result.message)
            self.assertTrue(any("综合整理第 1 层" in msg for msg in progress))
            self.assertTrue(any(ids[0].startswith("g") for ids in ids_seen))
            self.assertTrue(ids_seen[-1][0].startswith("r"))
            saved=dest.read_text(encoding="utf-8")
            for i in range(1,14):self.assertIn(f"【s{i}】",saved)
            self.assertLessEqual(len(saved),office.LIMIT)

    def test_all_ids_claimed_but_missing_section_rejected_without_write(self):
        with fixture_root() as root,permissions.strict_tests():
            a=root/"a.txt";b=root/"b.txt";out=root/"bad.md"
            a.write_text("甲数据"*1800,encoding="utf-8");b.write_text("乙数据"*1800,encoding="utf-8")
            plan=compound.compile_request(f'读取文件 "{a}"；读取文件 "{b}"；总结内容；保存到 "{out}"')
            model=Mock(side_effect=lambda req,source,sheet:
                       json.dumps({"text":"自称全部已读","sources":[r["id"] for r in json.loads(source)]},ensure_ascii=False))
            with permissions.using(permissions.grant_after_confirmation([permissions.intent(out)])),patch.object(
                    office,"write_new",wraps=office.write_new) as writer:
                result=compound.run(plan,model)
                writer.assert_not_called()
            self.assertFalse(result.completed);self.assertEqual(result.outcome,"failed")
            self.assertEqual(model.call_count,2);self.assertEqual(len(result.trace),2);self.assertFalse(out.exists())
            self.assertIn("实际证据",result.message);self.assertIn("甲数据",result.message);self.assertIn("乙数据",result.message)

    def test_total_budget_failure_never_calls_model_or_write(self):
        with fixture_root() as root,permissions.strict_tests():
            sources=[]
            for i in range(4):
                p=root/f"{i}.txt";p.write_text("文本"*8500,encoding="utf-8");sources.append(p)
            dest=root/"too-long.docx"
            plan=compound.compile_request("；".join([f'读取文件 "{s}"' for s in sources]+["总结资料",f'保存到 "{dest}"']))
            model=Mock()
            with permissions.using(permissions.grant_after_confirmation([permissions.intent(dest)])),patch.object(
                    office,"write_new",wraps=office.write_new) as writer:
                res=compound.run(plan,model)
                model.assert_not_called();writer.assert_not_called()
            self.assertEqual(res.outcome,"failed");self.assertEqual(len(res.trace),4)
            self.assertIn("未截断资料",res.message);self.assertFalse(dest.exists())

    def test_cancel_group_boundary_and_before_save(self):
        with fixture_root() as root,permissions.strict_tests():
            source=root/"input.txt";source.write_text("长资料"*3000,encoding="utf-8")
            dest=root/"cancel.md";plan=compound.compile_request(f'读取文件 "{source}"；总结内容；保存到 "{dest}"')
            model=ModelSubstitute();flag=[False]
            def progress(msg):
                if "第 1 组的所有" in msg:flag[0]=True
            with permissions.using(permissions.grant_after_confirmation([permissions.intent(dest)])),patch.object(
                    office,"write_new",wraps=office.write_new) as writer:
                res=compound.run(plan,model,progress,lambda:flag[0])
                writer.assert_not_called()
            self.assertEqual(res.outcome,"cancelled");self.assertEqual(len(model.calls),1)
            self.assertEqual(len(res.trace),1);self.assertFalse(dest.exists())
            self.assertIn("实际证据",res.message)
            self.assertIn("原始分段组 1",res.message)
            self.assertIn("s1.p1",res.message)
            # Deterministic calculation stage completes; cancel via progress
            # at the save boundary and never call the actual writer.
            flag[0]=False
            p=compound.compile_request(f'计算 8*9；保存到 "{dest}"')
            def before_save(msg):
                if "独占写入及回读" in msg:flag[0]=True
            with permissions.using(permissions.grant_after_confirmation([permissions.intent(dest)])),patch.object(
                    office,"write_new",wraps=office.write_new) as writer:
                res=compound.run(p,Mock(),before_save,lambda:flag[0])
                writer.assert_not_called()
            self.assertEqual(res.outcome,"cancelled");self.assertIn("8*9 = 72",res.message)
            self.assertFalse(dest.exists())

    def test_failed_write_no_retry_or_overwrite_and_precise_prior_result(self):
        with fixture_root() as root,permissions.strict_tests():
            dest=root/"uncertain.txt";p=compound.compile_request(f'计算 8*9；保存到 "{dest}"')
            real=office.write_new
            def uncertain(path,data,cancelled):
                real(path,data,cancelled)
                raise OSError("模拟丢失文件回执")
            with permissions.using(permissions.grant_after_confirmation([permissions.intent(dest)])),patch.object(
                    office,"write_new",side_effect=uncertain) as writer:
                first=compound.run(p,Mock());writer.assert_called_once()
                self.assertFalse(first.completed);self.assertTrue(dest.exists())
                stamp=file_sha(dest)
                self.assertIn("8*9 = 72",first.message)
                self.assertIn("不会自动重复、覆盖或删除",first.message)
                second=compound.run(p,Mock());writer.assert_called_once()
                self.assertEqual(second.outcome,"blocked")
                self.assertEqual(file_sha(dest),stamp)
                self.assertIn("8*9 = 72",dest.read_text(encoding="utf-8"))


if __name__=="__main__":unittest.main()
