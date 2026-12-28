import unittest
from pathlib import Path
from unittest.mock import patch
import dev_verify_local as d

class DevVerifyTests(unittest.TestCase):
    def test_python_compile_never_executes(self):
        ok=d.validate("python",{"main.py":"raise RuntimeError('must not execute')","README.md":"fixture"})
        self.assertTrue(ok.verified);self.assertEqual(ok.level,"python_syntax")
        bad=d.validate("python",{"main.py":"def invalid(:","README.md":"fixture"})
        self.assertEqual(bad.status,"failed");self.assertFalse(bad.verified)
    def test_fixed_and_existing_manifest_scope(self):
        self.assertEqual(d.validate("python",{"main.py":"pass"}).status,"failed")
        self.assertTrue(d.validate("python",{"src\\main.py":"pass"},manifest=("src\\main.py",)).verified)
        self.assertEqual(d.validate("python",{"main.py":"pass"},manifest=("other.py",)).status,"failed")
    def test_manifest_rejects_paths_before_compiler(self):
        bad_paths=("../main.c","C:/main.c","C:main.c","/main.c","\\\\server\\share\\main.c","a/../b.c","main.c:stream","NUL.c","aux.txt.c","dir//a.c","@args.c")
        with patch.object(d,"_discover") as discover:
            for name in bad_paths:
                with self.subTest(name=name):
                    self.assertEqual(d.validate("c",{name:"int x;"},manifest=(name,),allow_compiler=True).status,"failed")
            self.assertEqual(d.validate("c",{"a.c":"int x;","A.C":"int y;"},manifest=("a.c","A.C"),allow_compiler=True).status,"failed")
            discover.assert_not_called()
    def test_unsafe_directives_never_dispatch(self):
        snippets=(
          '#include "C:/private.txt"\nint x;',
          '#include "../private.h"\nint x;',
          '#include <../../private.h>\nint x;',
          '#define FILE "secret.h"\n#include FILE\nint x;',
          '#include_next <stdio.h>\nint x;',
          '#embed "secret.txt"\nint x;',
          '#if __has_include("secret.txt")\n#endif\nint x;',
          '#pragma GCC poison printf\nint x;',
          '#pragma GCC plugin("evil.dll")\nint x;',
          '_Pragma("GCC poison printf") int x;',
          'int main(){ __asm__(".incbin \\"secret\\""); }',
          '%:include <stdio.h>\nint x;',
          '#inc\\\nlude <stdio.h>\nint x;',
          '??=include <stdio.h>\nint x;',
          '#line 1 "secret"\nint x;',
          '#define JOIN(a,b) a ## b\nint x;',
          '/* leading */ #include "outside.h"\nint x;',
        )
        with patch.object(d,"_discover") as discover:
            for text in snippets:
                with self.subTest(snippet=text):
                    result=d.validate("c",{"a.c":text},manifest=("a.c",),allow_compiler=True)
                    self.assertEqual(result.status,"failed",result)
                    self.assertFalse(result.verified)
            discover.assert_not_called()
    def test_no_approval_no_compiler(self):
        with patch.object(d,"_discover") as discover:
            result=d.validate("c",{"main.c":"#include <stdio.h>\nint main(void){return 0;}"},manifest=("main.c",))
            self.assertEqual(result.status,"unavailable"); self.assertFalse(result.verified)
            discover.assert_not_called()
    def test_nested_header_and_missing_header(self):
        content={"src/test.cc":'#include "project.hpp"\nint x=1;',"include/project.hpp":"#pragma once\nint fixture();"}
        result=d.validate("cpp",content,manifest=tuple(content))
        self.assertEqual(result.status,"unavailable")
        bad=d.validate("cpp",{"src/test.cc":content["src/test.cc"]},manifest=("src/test.cc",))
        self.assertEqual(bad.status,"failed")
        content["other/project.hpp"]="#pragma once\n"
        result=d.validate("cpp",content,manifest=tuple(content))
        self.assertEqual(result.status,"failed")
    def test_unknown_toolchain_unavailable(self):
        with patch.object(d,"_discover",return_value=None):
            result=d.validate("c",{"x.c":"int x;"},manifest=("x.c",),allow_compiler=True)
            self.assertEqual(result.status,"unavailable");self.assertFalse(result.verified)
    def test_cancelled(self):
        result=d.validate("python",{"main.py":"pass","README.md":"fixture"},cancelled=lambda:True)
        self.assertEqual(result.status,"cancelled");self.assertFalse(result.verified)
    def test_fixed_argv_and_environment(self):
        chain=d.Toolchain(Path("D:/Qt/Tools/mingw1510_64"),Path("D:/Qt/Tools/mingw1510_64/bin/g++.exe"),(Path("D:/Qt/Tools/mingw1510_64/include"),))
        argv=d._argv(chain,"cpp",("src/main.cpp","app.h"))
        self.assertIn("-fsyntax-only",argv);self.assertIn("-nostdinc",argv);self.assertIn("-nostdinc++",argv)
        self.assertNotIn("-o",argv);self.assertNotIn("-shared",argv);self.assertEqual(argv[-2:],["./src/main.cpp","./app.h"])
        with patch.dict(d.os.environ,{"CPATH":"C:/private","GCC_EXEC_PREFIX":"C:/evil","COMPILER_PATH":"C:/evil"}):
            env=d._env(Path("E:/zd/.zdesk-state/tmp/fixture"),chain)
            self.assertNotIn("CPATH",env);self.assertNotIn("GCC_EXEC_PREFIX",env);self.assertNotIn("COMPILER_PATH",env)
            self.assertTrue(env["TEMP"].startswith("E:"))


class NativeBuildTests(unittest.TestCase):
    def test_explicit_build_requires_compiler_approval(self):
        with patch.object(d,"_discover") as discover:
            r=d.validate("c",{"main.c":"int main(void){return 0;}"},manifest=("main.c",),build=True)
            self.assertEqual(r.status,"unavailable");self.assertFalse(r.verified)
            discover.assert_not_called()
    def test_python_build_never_masquerades_as_run(self):
        r=d.validate("python",{"main.py":"raise RuntimeError('must not execute')","README.md":"fixture"},build=True,allow_compiler=True)
        self.assertEqual(r.status,"unavailable");self.assertEqual(r.level,"python_syntax");self.assertFalse(r.verified)
    def test_compiler_attributes_and_macro_payloads_blocked_before_native_build(self):
        snippets=[
            '__attribute__((section(".x\\n.incbin secret"))) int x;',
            '__declspec(dllexport) int x;',
            '[[gnu::section(".fixture")]] int x;',
            '#define EXTERNAL_HEADER "C:/secret.txt"\nint x;',
            '#define __GNUC__ 1\nint x;',
            '#define QT_WIDGETS_LIB 0\nint x;',
            '#undef WIN32\nint x;',
        ]
        with patch.object(d,"_discover") as discover:
            for snippet in snippets:
                r=d.validate("c",{"main.c":snippet},manifest=("main.c",),build=True,allow_compiler=True)
                self.assertEqual(r.status,"failed",r)
            discover.assert_not_called()
    def test_build_link_argv_uses_fixed_output_and_import_libraries(self):
        root=Path("D:/Qt/Tools/mingw1510_64");sdk=Path("D:/Qt/6.12.1/mingw_64")
        chain=d.Toolchain(root,root/"bin/g++.exe",(root/"include",),sdk)
        libs=tuple(sdk/"lib"/x for x in ("libQt6Widgets.a","libQt6Gui.a","libQt6Core.a"))
        with patch.object(d,"_link_tools",return_value=((root/"libexec",root/"bin"),libs)):
            argv=d._build_argv(chain,"qt_cpp",("main.cpp","mainwindow.cpp","mainwindow.h"),Path("E:/zd/.zdesk-state/tmp/fixture"))
        self.assertNotIn("-fsyntax-only",argv);self.assertIn("-fno-lto",argv)
        self.assertEqual(argv[argv.index("-o")+1],"./"+d.ARTIFACT_NAME)
        self.assertIn("./main.cpp",argv);self.assertIn("./mainwindow.cpp",argv)
        self.assertNotIn("./mainwindow.h",argv)
        self.assertEqual(argv[-5:],["-x","none",*map(str,libs)])
    def test_native_verified_requires_artifact_hash_and_size(self):
        self.assertFalse(d.Verification("verified","native_build").verified)
        self.assertFalse(d.Verification("verified","native_build",artifact_sha256="a"*64).verified)
        self.assertFalse(d.Verification("verified","native_build",artifact_sha256="z"*64,artifact_size=4096).verified)
        self.assertTrue(d.Verification("verified","native_build",artifact_sha256="a"*64,artifact_size=4096).verified)
    def test_missing_native_artifact_is_not_success(self):
        with patch.object(d,"_ordinary",return_value=False),patch.object(d.permissions,"require_internal"):
            with self.assertRaises(ValueError):d._artifact(Path("E:/zd/.zdesk-state/tmp/nonexistent-build"))
if __name__=="__main__":unittest.main()
