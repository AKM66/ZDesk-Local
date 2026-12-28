import json, tempfile, unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import Mock,patch
import project_local as p
import file_permissions as perm

C_SOURCE='#include "app.h"\n#include <stdio.h>\nint app_run(void) { puts("fixture"); return 0; }\n'
CPP_SOURCE='#include "app.h"\n#include <iostream>\nint app_run() { std::cout << "fixture"; return 0; }\n'
QT_HEADER='#pragma once\n#include <QMainWindow>\n#include <QLabel>\nclass MainWindow final : public QMainWindow {\npublic:\n    explicit MainWindow(QWidget *parent = nullptr);\nprivate:\n    QLabel *m_countLabel;\n};\n'
QT_SOURCE='#include "mainwindow.h"\n#include <QLabel>\nMainWindow::MainWindow(QWidget *parent) : QMainWindow(parent) {\n    m_countLabel = new QLabel("Fixture", this);\n    setCentralWidget(m_countLabel);\n}\n'
APP_SOURCE='def add(a, b):\n    return a + b\n\ndef main():\n    print(add(2, 3))\n'
TEST_SOURCE='import unittest\nfrom app import add\n\nclass TestApp(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n'

class ProjectMultiTests(unittest.TestCase):
    def fixture(self):return tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="new-project-qa-")
    def test_fixed_languages_and_default_output(self):
        for prompt,lang,keys in (
            ("生成一个 Python 记账项目","python",("main.py","README.md")),
            ("生成一个模块化 Python 计算器项目","python",("main.py","app.py","test_app.py","README.md")),
            ("生成一个 C语言 计算器工程","c",("main.c","app.c","app.h","CMakeLists.txt","README.md")),
            ("生成一个 C++ 学生管理系统工程","cpp",("main.cpp","app.cpp","app.h","CMakeLists.txt","README.md")),
            ("生成一个 Qt/C++ 计算器界面工程","qt_cpp",("main.cpp","mainwindow.cpp","mainwindow.h","CMakeLists.txt","README.md")),
        ):
            with self.subTest(prompt=prompt):
                plan=p.compile_project(prompt)
                self.assertEqual(plan.language,lang)
                self.assertEqual(tuple(Path(x).name for x in plan.files),keys)
                self.assertEqual(Path(plan.root).parent,perm.default_output_root())
                self.assertIn(plan.root,plan.directories)
                self.assertEqual(len(p.intents(plan)),len(plan.files)+len(plan.directories))
                d=p.describe(plan)
                for path in (*plan.files,*plan.directories):self.assertIn(path,d)
                self.assertIn("\n",d)
                self.assertFalse(Path(plan.root).exists())
    def test_all_explicit_directories_requiring_grants(self):
        with self.fixture() as folder,perm.strict_tests():
            parent=Path(folder)/"parent";out=parent/"new"
            plan=p.compile_project(f'创建C计算器工程，保存到 "{out}"')
            self.assertEqual(plan.directories,(str(parent),str(out)))
            self.assertFalse(parent.exists())
            model=Mock(return_value=json.dumps({"app.c":C_SOURCE}))
            # Approving only files does not authorize creation of the root.
            grant=perm.grant_after_confirmation([perm.intent(path,"create") for path in plan.files])
            with perm.using(grant),self.assertRaises(perm.FilePermissionError):p.run(plan,model)
            model.assert_not_called();self.assertFalse(parent.exists())
            with perm.using(perm.grant_after_confirmation(p.intents(plan))):
                result=p.run(plan,model)
            self.assertTrue(result["verified"],result)
            self.assertEqual(result["created_directories"],[str(parent),str(out)])
            self.assertEqual((out/"app.c").read_text(encoding="utf-8"),C_SOURCE)
            self.assertTrue((out/"CMakeLists.txt").exists())
    def test_c_cpp_qt_fixed_templates_schema_no_model_paths(self):
        for phrase,expected,source in (
            ("生成一个 C语言 计数器项目","app.c",C_SOURCE),
            ("生成一个 C++ 计数器项目","app.cpp",CPP_SOURCE),
            ("生成一个 Qt C++ 计数器界面项目","mainwindow.cpp",QT_SOURCE),
        ):
            with self.fixture() as folder,perm.strict_tests(),self.subTest(phrase=phrase):
                plan=p.compile_project(phrase,default_root=Path(folder));out=Path(plan.root);calls=[]
                def structured(request,context,schema):
                    self.assertEqual(schema["required"],["mainwindow.h","mainwindow.cpp"] if plan.language=="qt_cpp" else [expected]);self.assertFalse(schema["additionalProperties"])
                    self.assertNotIn(str(out),request);self.assertNotIn(str(out),context)
                    calls.append(expected)
                    return json.dumps({"mainwindow.h":QT_HEADER,expected:source} if plan.language=="qt_cpp" else {expected:source})
                ordinary=Mock()
                with perm.using(perm.grant_after_confirmation(p.intents(plan))):
                    result=p.run(plan,ordinary,generate_json=structured)
                self.assertTrue(result["verified"],result)
                self.assertEqual(calls,[expected]);ordinary.assert_not_called()
                self.assertEqual(set(x.name for x in out.iterdir()),set(Path(x).name for x in plan.files))
                self.assertEqual((out/expected).read_text(encoding="utf-8"),source)
                cmake=(out/"CMakeLists.txt").read_text(encoding="utf-8")
                if plan.language=="qt_cpp":
                    self.assertIn('find_package(Qt${QT_VERSION_MAJOR}',cmake)
                    self.assertIn('Qt${QT_VERSION_MAJOR}::Widgets',cmake)
                    self.assertNotIn("\\",cmake)
                    self.assertIn("Qt5", (out/"README.md").read_text(encoding="utf-8"))
                    self.assertEqual((out/"mainwindow.h").read_text(encoding="utf-8"),QT_HEADER)
    def test_qt_header_source_checked_and_repaired_together(self):
        with self.fixture() as folder,perm.strict_tests():
            plan=p.compile_project("生成 Qt 计数器工程",default_root=Path(folder))
            bad=QT_HEADER.replace("QLabel *m_countLabel;","")
            calls=[]
            def generate(request,context,schema):
                calls.append(request)
                return json.dumps({"mainwindow.h":bad if len(calls)==1 else QT_HEADER,"mainwindow.cpp":QT_SOURCE})
            with perm.using(perm.grant_after_confirmation(p.intents(plan))):
                result=p.run(plan,Mock(),generate_json=generate)
            self.assertTrue(result["verified"])
            self.assertEqual(len(calls),2)
            self.assertIn("m_countLabel",calls[1])
            self.assertEqual((Path(plan.root)/"mainwindow.h").read_text(encoding="utf-8"),QT_HEADER)
    def test_qt_header_moc_and_invalid_interface_blocked(self):
        for header in (QT_HEADER.replace("explicit ",""), QT_HEADER.replace("public QMainWindow","public QWidget"), QT_HEADER.replace("private:","Q_OBJECT\nsignals:\n    void changed();\nprivate:"), QT_HEADER.replace("#include <QLabel>","#include <QProcess>")):
            with self.fixture() as folder,perm.strict_tests():
                plan=p.compile_project("生成 Qt 计数器工程",default_root=Path(folder))
                model=Mock(return_value=json.dumps({"mainwindow.h":header,"mainwindow.cpp":QT_SOURCE}))
                with perm.using(perm.grant_after_confirmation(p.intents(plan))),self.assertRaises(ValueError):p.run(plan,model)
                self.assertFalse(Path(plan.root).exists())
    def test_qt_redundant_annotations_normalized_before_validation(self):
        with self.fixture() as folder,perm.strict_tests():
            plan=p.compile_project("生成 Qt 计数器工程",default_root=Path(folder))
            header=QT_HEADER.replace("public:","Q_OBJECT\npublic:").replace("private:","private slots:\n    void updateCount();\nprivate:")
            cpp=QT_SOURCE+"\nvoid MainWindow::updateCount() { m_countLabel->setText(\"1\"); }\n"
            model=Mock(return_value=json.dumps({"mainwindow.h":header,"mainwindow.cpp":cpp}))
            with perm.using(perm.grant_after_confirmation(p.intents(plan))):
                result=p.run(plan,model)
            self.assertTrue(result["verified"])
            actual=(Path(plan.root)/"mainwindow.h").read_text(encoding="utf-8")
            self.assertNotIn("Q_OBJECT",actual);self.assertNotIn("slots",actual)
            self.assertIn("void updateCount();",actual);model.assert_called_once()
    def test_qt_moc_semantics_and_macros_are_not_normalized(self):
        for addition in ("signals:\n    void changed();","Q_PROPERTY(int count READ count)", "#define CHANGE 1", "Q_INVOKABLE void run();"):
            content={"mainwindow.h":QT_HEADER.replace("public:","Q_OBJECT\n"+addition+"\npublic:"),"mainwindow.cpp":QT_SOURCE}
            with self.assertRaises(ValueError):p._normalize_qt_batch(content)
    def test_python_modular_batches_actual_test_api(self):
        with self.fixture() as folder,perm.strict_tests():
            plan=p.compile_project("生成一个模块化Python加法计算器项目",default_root=Path(folder))
            out=Path(plan.root);calls=[]
            def structured(request,context,schema):
                key=schema["required"][0];calls.append(key)
                if key=="app.py":return json.dumps({key:APP_SOURCE})
                self.assertIn("def add",json.loads(context)["app.py"])
                return json.dumps({key:TEST_SOURCE})
            with perm.using(perm.grant_after_confirmation(p.intents(plan))):
                result=p.run(plan,Mock(),generate_json=structured)
            self.assertTrue(result["verified"],result)
            self.assertEqual(calls,["app.py","test_app.py"])
            self.assertIn("from app import main",(out/"main.py").read_text(encoding="utf-8"))
            self.assertIn("未自动执行",(out/"README.md").read_text(encoding="utf-8"))
    def test_manifest_tamper_or_model_extra_path_never_writes(self):
        with self.fixture() as folder,perm.strict_tests():
            plan=p.compile_project("生成C++记账项目",default_root=Path(folder));out=Path(plan.root)
            forged=replace(plan,files=plan.files+(str(out/"evil.py"),))
            with self.assertRaises(ValueError):p.intents(forged)
            forged=replace(plan,language="c")
            with self.assertRaises(ValueError):p.intents(forged)
            model=Mock(return_value=json.dumps({"app.cpp":CPP_SOURCE,"setup.bat":"echo bad"}))
            with perm.using(perm.grant_after_confirmation(p.intents(plan))),self.assertRaises(ValueError):p.run(plan,model)
            self.assertEqual(model.call_count,2);self.assertFalse(out.exists())
    def test_reject_unknown_toolchain_ambiguous_and_extra_action(self):
        for text in (
            "生成一个STM32 C 项目","生成 Python 和 C++ 计算器项目",
            "生成一个简单的Qt项目","生成 Qt QML 计算器工程",
            "生成C++计数器工程然后运行代码","生成 Python 记账项目然后发布到Github",
            "生成Python项目保存到 C:relative","生成C++计算器工程保存到 E:/demo/../bad",
            "生成C++计算器工程保存到 E:/demo/CON",
        ):
            with self.subTest(text=text),self.assertRaises(ValueError):p.compile_project(text)
    def test_unsafe_generated_source_rejected(self):
        for goal,content in (
            ("生成C计算器工程",{"app.c":'#include "app.h"\n#include "evil.h"\nint app_run(void){return 0;}' }),
            ("生成C++计算器工程",{"app.cpp":'#include "app.h"\nint app_run(){system("not allowed");return 0;}' }),
            ("生成Qt/C++窗口工程",{"mainwindow.h":QT_HEADER,"mainwindow.cpp":'#include "mainwindow.h"\n#include <QNetworkAccessManager>\nMainWindow::MainWindow(QWidget *parent):QMainWindow(parent) {}'}),
            ("生成Python计算器工程",{"main.py":"import subprocess\n","README.md":"fixture"}),
        ):
            with self.fixture() as folder,perm.strict_tests(),self.subTest(goal=goal):
                plan=p.compile_project(goal,default_root=Path(folder));model=Mock(return_value=json.dumps(content))
                with perm.using(perm.grant_after_confirmation(p.intents(plan))),self.assertRaises(ValueError):p.run(plan,model)
                self.assertFalse(Path(plan.root).exists())
    def test_explicit_compiler_consent_and_unavailable_honest(self):
        with self.fixture() as folder,perm.strict_tests():
            out=Path(folder)/"checked"
            plan=p.compile_project(f'生成 C++ 计算器工程并编译检查，保存到 "{out}"')
            self.assertTrue(plan.verify_compiler)
            self.assertIn("隔离临时目录",p.describe(plan))
            gen=Mock(return_value=json.dumps({"app.cpp":CPP_SOURCE}))
            with patch.object(p,"_verification",return_value={"status":"unavailable","level":"static_only","diagnostics":("未找到可信工具链",)}) as verify:
                with perm.using(perm.grant_after_confirmation(p.intents(plan))):
                    result=p.run(plan,gen,allow_compiler=True)
            self.assertTrue(result["verified"],result)
            verify.assert_called_once();self.assertTrue(verify.call_args.kwargs["allow_compiler"])
            self.assertIn("未找到可信工具链",result["message"])
        with self.fixture() as folder,perm.strict_tests():
            plan=p.compile_project("生成 C++ 计算器工程",default_root=Path(folder))
            with perm.using(perm.grant_after_confirmation(p.intents(plan))),self.assertRaises(ValueError):
                p.run(plan,Mock(),allow_compiler=True)
            self.assertFalse(Path(plan.root).exists())
    def test_destination_created_during_generation_not_overwritten(self):
        with self.fixture() as folder,perm.strict_tests():
            plan=p.compile_project("生成C++计算器工程",default_root=Path(folder));out=Path(plan.root)
            def competing_process(*_):
                out.mkdir();(out/"sentinel.txt").write_text("existing",encoding="utf-8")
                return json.dumps({"app.cpp":CPP_SOURCE})
            with perm.using(perm.grant_after_confirmation(p.intents(plan))),self.assertRaises(FileExistsError):p.run(plan,competing_process)
            self.assertEqual([x.name for x in out.iterdir()],["sentinel.txt"])
    def test_partial_cancel_after_authorized_directory_creation(self):
        with self.fixture() as folder,perm.strict_tests():
            plan=p.compile_project("生成C++计算器工程",default_root=Path(folder));out=Path(plan.root)
            stopped=False
            def progress(message):
                nonlocal stopped
                if message.startswith("新建并回读 app.cpp"):stopped=True
            with perm.using(perm.grant_after_confirmation(p.intents(plan))):
                result=p.run(plan,Mock(return_value=json.dumps({"app.cpp":CPP_SOURCE})),progress,lambda:stopped)
            self.assertFalse(result["verified"])
            self.assertEqual([x.name for x in out.iterdir()],["main.cpp"])
            self.assertEqual(result["created"],[str(out/"main.cpp")])
            self.assertEqual(result["created_directories"],[str(out)])

if __name__=="__main__":unittest.main()
