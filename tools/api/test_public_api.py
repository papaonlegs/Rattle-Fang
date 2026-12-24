import hashlib
import json
import subprocess
from pathlib import Path
import tempfile
import unittest

import public_api as api


class MemoryReader:
    def __init__(self, source, extras=None, revision=api.BASELINE):
        self.revision = revision
        self.data = {"src/lib.rt": source,
                     api.PIN_FILE: "    uses: CS21B043/setup-rattle@" + "a" * 40 + "\n"
                                   "      commit: " + "b" * 40 + "\n",
                     api.BAZEL_FILE: "9.3.1\n"}
        for path in api.PIN_CHECKS:
            self.data[path] = self.data[api.PIN_FILE]
        self.data.update(extras or {})

    @property
    def files(self):
        return {k: hashlib.sha256(v.encode()).hexdigest() for k, v in self.data.items()}

    def sources(self):
        return {p for p in self.data if p.startswith("src/")}

    def read(self, path, limit=api.MAX_FILE):
        if path not in self.data or len(self.data[path].encode()) > limit:
            raise api.InventoryError("missing or excessive fixture source")
        return self.data[path]

    def exists(self, path):
        return path in self.data


class PublicApiTests(unittest.TestCase):
    def manifest(self, source, extras=None):
        return api.generate(MemoryReader(source, extras))

    def test_layout_comments_private_body_and_nested_generic_format(self):
        a = '#![dialect(Rust)]\npub fn f(x: Vec<Vec<u8>>) -> usize { 1 }\nfn hidden() { }'
        b = '#![ dialect ( Rust ) ]\n/* nested /* comment */ here */ pub fn f ( x : Vec < Vec < u8 > > ) -> usize { 2 }'
        self.assertEqual(self.manifest(a), self.manifest(b))
        self.assertEqual(api.difference(self.manifest(a), self.manifest(b)), [])
        shift = self.manifest("pub fn f(x: Vec<Vec<[u8; 8 >> 1]>>) {}")
        declaration = shift["entries"]["fang::f|fn"]["declaration"]
        self.assertIn("8 >> 1", declaration)
        self.assertIn("] > >", declaration)
        self.assertEqual(api.lex('b"/* not a comment */" // gone\nr#"// not a comment"#'),
                         ['b"/* not a comment */"', 'r#"// not a comment"#'])

    def test_add_remove_change_fields_variants_methods_and_generic_bounds(self):
        old = self.manifest("pub struct A { pub field: u8 }\npub enum E { One }\n"
                            "impl A { pub fn get<F: Clone>(&self, f: F) -> u8 { 1 } }\n"
                            "pub fn gone() {}")
        new = self.manifest("pub struct A { pub field: u16, pub added: u8 }\npub enum E { One, Two }\n"
                            "impl A { pub fn get<F: Copy>(&self, f: F) -> u8 { 1 } }\n"
                            "pub fn added() {}")
        changes = {c["key"]: c for c in api.difference(old, new)}
        self.assertEqual(changes["fang::gone|fn"]["change"], "removed")
        self.assertEqual(changes["fang::added|fn"]["classification"], "additive")
        self.assertEqual(changes["fang::A.field|field"]["classification"], "potentially_breaking")
        self.assertEqual(changes["fang::A.added|field"]["classification"], "potentially_breaking")
        self.assertEqual(changes["fang::E::Two|variant"]["classification"], "potentially_breaking")
        method = next(c for k, c in changes.items() if "fang::A::get|method" in k)
        self.assertEqual(method["change"], "changed")
        self.assertIn("Copy", method["after"]["declaration"])

    def test_reexport_reachable_type_alias_impl_trait_and_experimental(self):
        root = "#![dialect(Rust)]\nmod inner;\npub use crate::inner::{Data as Alias, Contract};\n" \
               "pub mod testing { pub fn probe() -> u8 { 0 } }\n" \
               "pub trait BufferedHttpTransport { fn read(&mut self) -> usize; }\n" \
               "pub use crate::BufferedHttpTransport as AlternateTransport;\n" \
               "impl BufferedHttpTransport for std::net::TcpStream { fn read(&mut self) -> usize { 0 } }"
        inner = """
        pub struct Hidden { pub count: usize }
        pub struct Data<'a> { pub value: &'a Hidden, private: u8 }
        pub trait Contract { type Out; const N: usize; fn required(&self) -> Self::Out; fn given(&self) {} }
        impl<'a> Data<'a> { pub fn hidden(&self) -> &Hidden { panic!("no") } fn private(&self) {} }
        impl<'a> Contract for Data<'a> { type Out = Hidden; const N: usize = 1; fn required(&self) -> Hidden { panic!("no") } }
        """
        m = self.manifest(root, {"src/inner.rt": inner})["entries"]
        self.assertEqual(m["fang::Alias|struct"]["origin"], "crate::inner::Data")
        self.assertEqual(m["fang::Alias|struct"]["reexport"], "crate::inner::Data")
        self.assertTrue(m["fang::Alias|struct"]["details"]["has_private_fields"])
        self.assertIn("fang::Alias.value|field", m)
        self.assertIn("reachable::crate::inner::Hidden|struct", m)
        self.assertIn("reachable::crate::inner::Hidden.count|field", m)
        self.assertEqual(m["fang::Contract::required|method"]["details"]["provided"], False)
        self.assertEqual(m["fang::Contract::given|method"]["details"]["provided"], True)
        self.assertIn("fang::Contract::Out|associated_type", m)
        self.assertIn("fang::Contract::N|associated_const", m)
        self.assertTrue(any("trait_impl" in k and "Contract" in k for k in m))
        self.assertFalse(any("::private|method" in k for k in m))
        self.assertEqual(m["fang::testing::probe|fn"]["scope"], "experimental_testing")
        self.assertEqual(m["fang::BufferedHttpTransport|trait"]["scope"], "experimental_transport")
        self.assertEqual(m["fang::AlternateTransport|trait"]["scope"], "experimental_transport")
        self.assertTrue(any(k.startswith("trait_impl::fang::BufferedHttpTransport for std::net::TcpStream") for k in m))

    def test_labels_method_names_and_generic_shadowing_do_not_reach_private_items(self):
        source = """
        mod hidden;
        use crate::hidden::Same as T;
        fn target() {}
        fn not_found() {}
        pub struct A { pub not_found: u8 }
        impl A {
            pub fn target(&self, not_found: u8) {}
            pub fn generic<T>(&self, target: T) -> T { target }
        }
        pub struct Generic<T> { pub value: T }
        """
        extras = {"src/hidden.rt": "pub struct Same { pub value: u8 }"}
        m = self.manifest(source, extras)["entries"]
        self.assertFalse(any(key.startswith("reachable::") for key in m))
        method = next(row for key, row in m.items() if "fang::A::generic|method" in key)
        self.assertNotIn("T", method["bindings"])
        self.assertNotIn("target", method["bindings"])
        self.assertNotIn("not_found", m["fang::A.not_found|field"]["bindings"])
        self.assertNotIn("T", m["fang::Generic.value|field"]["bindings"])
        m = self.manifest(source + "pub fn actual() -> T { panic!(\"no\") }", extras)["entries"]
        self.assertIn("reachable::crate::hidden::Same|struct", m)
        self.assertEqual(m["fang::actual|fn"]["bindings"]["T"], "crate::hidden::Same")

    def test_where_bound_and_variant_field_labels_have_distinct_roles(self):
        source = """
        mod inner;
        use crate::inner::{Hidden, Label};
        pub fn f() where Hidden: Clone {}
        pub enum E { Named { Label: u8 } }
        """
        m = self.manifest(source, {"src/inner.rt": "pub struct Hidden; pub struct Label;"})["entries"]
        self.assertIn("reachable::crate::inner::Hidden|struct", m)
        self.assertNotIn("reachable::crate::inner::Label|struct", m)
        self.assertEqual(m["fang::f|fn"]["bindings"]["Hidden"], "crate::inner::Hidden")
        self.assertNotIn("Label", m["fang::E::Named|variant"]["bindings"])

    def test_explicit_import_binding_change_and_reexport_change(self):
        root1 = "mod a;\nmod b;\nuse crate::a::Data;\npub fn get() -> Data { panic!(\"no\") }\npub use crate::a::Data as Public;"
        root2 = root1.replace("crate::a::Data", "crate::b::Data")
        extras = {"src/a.rt": "pub struct Data;", "src/b.rt": "pub struct Data;"}
        old, new = self.manifest(root1, extras), self.manifest(root2, extras)
        changes = {x["key"]: x for x in api.difference(old, new)}
        self.assertIn("fang::get|fn", changes)
        self.assertEqual(changes["fang::get|fn"]["before"]["declaration"], changes["fang::get|fn"]["after"]["declaration"])
        self.assertNotEqual(changes["fang::get|fn"]["before"]["bindings"], changes["fang::get|fn"]["after"]["bindings"])
        self.assertIn("fang::Public|struct", changes)

    def test_nested_reexport_and_private_shape(self):
        root = "mod outer; pub use crate::outer::{Part, Pair};"
        extras = {"src/outer.rt": "mod child; pub use self::child::Part; pub struct Pair(pub u8, u8);",
                  "src/outer/child.rt": "pub struct Part { pub data: Vec<u8> }"}
        m = self.manifest(root, extras)["entries"]
        self.assertIn("fang::Part.data|field", m)
        self.assertEqual(m["fang::Part|struct"]["origin"], "crate::outer::child::Part")
        self.assertIn("fang::Pair.0|field", m)
        self.assertTrue(m["fang::Pair|struct"]["details"]["has_private_fields"])
        self.assertNotIn("fang::Pair.1|field", m)

    def test_named_contracts_preserve_entire_signature_and_ignore_private_body(self):
        source = """#![dialect(Rattle)]
        mod chunks;
        struct cr;
        pub fn check<T>(x: T) -> bool where T: Copy
            requires input { x ≡ x }
            ensures cr { result ≡ true }
            ensures lf { result ≡ true }
        { true }
        pub fn after() {}
        """
        helper = """#![dialect(Rattle)]
        #[total]
        pub(super) fn delimiter(byte: u8) -> bool
            ensures cr { result ≡ true }
            ensures lf { result ≡ false }
        { false }
        """
        def generate(src=source, private=helper):
            return self.manifest(src, {"src/chunks.rt": private})

        base = generate()
        key = "fang::check|fn"
        self.assertEqual(set(base["entries"]), {key, "fang::after|fn"})
        row = base["entries"][key]
        self.assertIn("requires input { x ≡ x } ensures cr { result ≡ true } "
                      "ensures lf { result ≡ true }", row["declaration"])
        self.assertNotIn("cr", row["bindings"])
        self.assertEqual(base, generate(private=helper.replace("ensures cr", "ensures prior")))
        self.assertEqual(base, generate(source.replace("{ true }", "{ false }")))
        for old, new in [("requires input", "requires pre"), ("ensures cr", "ensures checked"),
                         ("ensures lf { result ≡ true }", "ensures lf { result ≡ false }")]:
            with self.subTest(old=old):
                changes = api.difference(base, generate(source.replace(old, new)))
                self.assertEqual([(c["key"], c["classification"]) for c in changes],
                                 [(key, "potentially_breaking")])

    def test_private_explicit_rattle_proof_helpers_do_not_hide_public_api(self):
        root = "mod helper; pub fn ordinary() -> u8 { 1 }"
        helper = """#![dialect(Rattle)]
        use std::vec::Vec;
        ghost { from Rattle.core.specs.Sequences.Slice use HasAt };
        ghost { from Prim.Native.Nat use min };
        #[derive(Drop)]
        pub(crate) struct State {
            bytes: usize,
            ghost charged: { bytes ≡ 0 },
            ghost bounded: { (bytes ≤ 4096) × (min bytes 4096 ≡ bytes) },
        }
        impl State {
            #[partial]
            #[unconfined]
            pub(crate) fn push(&mut self, data: &[u8])
                ensures sticky { self.new.bytes ≡ self.old.bytes }
            {}
        }
        #[derive(Drop)]
        pub(crate) enum ResultKind { Yes, No }
        """
        base = self.manifest("pub fn ordinary() -> u8 { 1 }")
        candidate = self.manifest(root, {"src/helper.rt": helper})
        self.assertEqual(candidate, base)
        changed = self.manifest(root.replace("-> u8", "-> u16"), {"src/helper.rt": helper})
        self.assertEqual([x["key"] for x in api.difference(candidate, changed)], ["fang::ordinary|fn"])
        self.assertEqual(candidate, self.manifest(root, {"src/helper.rt": helper.replace("bytes ≡ 0", "bytes ≡ 1")}))

        # Proof imports/fields are not a way to suppress a public or reachable
        # declaration. Their API-level semantics remain unsupported.
        with self.assertRaisesRegex(api.InventoryError, "proof-only helper.*reachable"):
            self.manifest(root + "pub use crate::helper::Public;", {
                "src/helper.rt": helper + "pub struct Public;"
            })
        with self.assertRaisesRegex(api.InventoryError, "proof-only helper.*reachable"):
            self.manifest(root + "pub fn reachable() -> helper::Public { panic!() }", {
                "src/helper.rt": helper + "pub struct Public;"
            })
        with self.assertRaises(api.InventoryError):
            self.manifest(root.replace("mod helper", "pub mod helper"), {"src/helper.rt": helper})
        # The reachable declaration worklist must also reject indirect reach
        # through public fields, intermediate private aliases, or impl methods.
        public_helper = {"src/helper.rt": helper + "pub struct Public;"}
        for exposure in (
                "pub struct Wrapper { pub value: helper::Public }",
                "pub type PublicAlias = helper::Public;",
                "type Bridge = helper::Public; pub fn wrapped() -> Bridge { panic!() }",
        ):
            with self.subTest(exposure=exposure), self.assertRaisesRegex(api.InventoryError, "proof-only helper.*reachable"):
                self.manifest(root + exposure, public_helper)
        with self.assertRaisesRegex(api.InventoryError, "proof-only helper.*reachable"):
            self.manifest(root + "pub struct Owner;", {
                "src/helper.rt": helper + "impl crate::Owner { pub fn from_helper(&self) {} }"
            })
        with self.assertRaisesRegex(api.InventoryError, "proof-only helper.*reachable"):
            self.manifest(root + "pub struct Owner; pub trait Trait { fn checked(&self); }", {
                "src/helper.rt": helper + "impl crate::Trait for crate::Owner { fn checked(&self) {} }"
            })

    def test_ghost_helper_subset_fails_closed_outside_exact_grammar(self):
        root = "mod helper; pub fn ordinary() {}"
        import_line = "ghost { from Prim.Native.Nat use min };"
        valid = "#![dialect(Rattle)]\n" + import_line + "\nfn internal() {}"
        self.assertEqual(self.manifest(root, {"src/helper.rt": valid}),
                         self.manifest("pub fn ordinary() {}"))
        for extra in ("#![dialect(Rattle)]", "#![dialect(Rust)]"):
            before = valid.replace("#![dialect(Rattle)]", "#![dialect(Rattle)]\n" + extra)
            after = valid + "\n" + extra + "\nfn later() {}"
            for bad in (before, after):
                with self.subTest(dialect=extra, source=bad), self.assertRaisesRegex(api.InventoryError, "duplicate or conflicting dialect"):
                    self.manifest(root, {"src/helper.rt": bad})
        for bad in (
                valid.replace("Rattle", "Rust"),
                valid.replace(import_line, "ghost value: { Nat };"),
                valid.replace(import_line, "pub " + import_line),
                valid.replace(import_line, "ghost { from Prim.Native.Nat use min }"),
                valid.replace(import_line, "ghost { from Prim.Native.Nat use min; pub fn hidden() {} };"),
                valid.replace(import_line, "ghost { from Prim.Native.Nat use * };"),
                valid.replace(import_line, "ghost { from Prim.Native.Nat use min as m };"),
                valid.replace(import_line, "ghost {};"),
                valid + "struct Bad { ghost invariant: {} }",
                valid + "struct Bad { pub ghost invariant: { true } }",
                valid + "struct Bad { #![dialect(Rust)] ghost invariant: { true } }",
                valid + "struct Bad; impl Bad { #![dialect(Rust)] fn f() {} }",
                valid + "struct Bad(#![dialect(Rust)] u8);",
                valid + "enum Bad { #![dialect(Rust)] V }",
                valid + "enum Bad { V(#![dialect(Rust)] u8) }",
                valid + "enum Bad { V { #![dialect(Rust)] field: u8 } }",
                valid + "trait Bad { #![dialect(Rust)] fn f(); }",
                valid + "trait Bad { #[partial] fn f(); }",
                valid + "struct Bad { ghost invariant: { true } u8 }",
                valid + "struct Bad { ghost invariant: { true }, ghost invariant: { false } }",
                valid + "struct Bad(ghost invariant: { true });",
                valid + "enum Bad { Named { ghost invariant: { true } } }",
                valid + "#[unknown] fn internal2() {}",
                valid + "#[derive(Drop)] fn bad() {}",
                valid + "#[partial] const BAD: usize = 0;",
                valid + "struct S; impl S { #[derive(Drop)] fn bad() {} }",
                "#![dialect(Rattle)] #[derive(Drop)] struct NoImport;",
                "#![dialect(Rattle)] #[partial] fn NoImport() {}",
                "#![dialect(Rattle)] struct NoImport { ghost fact: { true } }",
        ):
            with self.subTest(source=bad), self.assertRaises(api.InventoryError):
                self.manifest(root, {"src/helper.rt": bad})
        with self.assertRaises(api.InventoryError):
            self.manifest("#![dialect(Rattle)] " + import_line + " pub fn ordinary() {}")

    def test_contract_boundary_on_trait_method_and_noncontract_nested_type(self):
        source = "pub trait T { fn read(&self) -> u8 ensures code { result ≡ 1 }; }"
        row = self.manifest(source)["entries"]["fang::T::read|method"]
        self.assertFalse(row["details"]["provided"])
        self.assertIn("ensures code { result ≡ 1 }", row["declaration"])
        # A generic type argument or parameter is not a function contract.
        plain = self.manifest("pub fn f(ensures: u8) -> Option<ensures> { None }")
        self.assertIn("Option < ensures >", plain["entries"]["fang::f|fn"]["declaration"])

    def test_unknown_or_malformed_contract_sequence_fails_closed(self):
        for tail in ["ensures cr more { true } {}", "ensures cr { true } unknown lf { true } {}",
                     "unknown cr { true } {}", "requires (bad) { true } {}",
                     "ensures empty {} {}", "ensures cr { true } fn swallowed() {}",
                     "ensures cr { true }", "ensures cr { true };", "ensures cr ;",
                     "decreases named { 1 } {}", "ensures * cr { true } {}"]:
            with self.subTest(tail=tail), self.assertRaises(api.InventoryError):
                self.manifest("pub fn f() " + tail)

    def test_test_only_and_private_visibility(self):
        source = "pub fn stable() {} #[cfg(test)] pub fn excluded() {} #[test] fn unit() {} " \
                 "pub(crate) fn restricted() {} #[cfg(test)] mod tests;"
        m = self.manifest(source, {"src/tests.rt": "pub fn not_exported() {}"})["entries"]
        self.assertEqual(set(m), {"fang::stable|fn"})

    def test_unsupported_and_malformed_fail_closed(self):
        for source in ("pub fn broken( {", "pub fn broken {}", "pub fn f() -> {}",
                       "pub use crate::*;", "pub use std::net::TcpStream;", "pub unknown X;",
                       "#[cfg(feature = \"x\")] pub fn f() {}", "#[invent] pub struct X;",
                       "#[derive(Unknown)] pub struct X;", "unknown! { pub fn hidden() {} }",
                       "pub struct X { pub field }", "pub enum E { A B }", "pub type X;",
                       "pub struct X; /* unterminated", "pub fn f() {} mod missing;",
                       "pub struct X; pub use self::X as X;"):
            with self.subTest(source=source), self.assertRaises(api.InventoryError):
                self.manifest(source)
        with self.assertRaises(api.InventoryError):
            self.manifest("pub fn f() {}", {"src/orphan.rt": "pub fn missing() {}"})

    def test_trait_required_member_add_is_potentially_breaking(self):
        old = self.manifest("pub trait T { fn f(&self); }")
        new = self.manifest("pub trait T { fn f(&self); fn g(&self); }")
        change = next(c for c in api.difference(old, new) if c["key"] == "fang::T::g|method")
        self.assertEqual(change["classification"], "potentially_breaking")

    def test_stale_snapshot_and_intentional_transition_visible(self):
        base = MemoryReader("pub fn f() -> u8 { 1 }", revision="a" * 40)
        old = api.generate(base)
        base.data[api.MANIFEST] = api.encoded(old)
        head = MemoryReader("pub fn f() -> u16 { 1 }", revision="b" * 40)
        new = api.generate(head)
        head.data[api.MANIFEST] = api.encoded(old)
        _, _, changes, _, errors = api.compare_readers(base, head)
        self.assertEqual(changes[0]["classification"], "potentially_breaking")
        self.assertTrue(any("stale" in e for e in errors))
        head.data[api.MANIFEST] = api.encoded(new)
        _, _, changes, _, errors = api.compare_readers(base, head)
        self.assertTrue(any("transition record required" in e for e in errors))
        path = api.transition_path(old, new)
        record = {"schema_version": 1, "base_manifest_sha256": api.manifest_digest(old),
                  "candidate_manifest_sha256": api.manifest_digest(new), "classification": "potentially_breaking",
                  "issue": 417, "reason": "Experimental signature changed intentionally after review."}
        head.data[path] = api.encoded(record)
        _, _, changes, intention, errors = api.compare_readers(base, head)
        self.assertFalse(errors)
        self.assertEqual(intention, record)
        report = api.readable(base.revision, head.revision, changes, intention, errors)
        self.assertIn("fang::f", report)
        self.assertIn("potentially_breaking", report)
        self.assertIn("fang::f&#124;fn", report)
        self.assertNotIn("&&#35;", report)
        self.assertIn("requires maintainer review", report)
        self.assertIn("u8", report)
        self.assertIn("u16", report)
        head.data[path] = api.encoded(dict(record, classification="additive"))
        self.assertTrue(api.compare_readers(base, head)[-1])

    def test_bootstrap_exact_revision_without_api_changes(self):
        base = MemoryReader("pub fn f() {}")
        head = MemoryReader("pub fn f() { panic!(\"no\") }", revision="c" * 40)
        head.data[api.MANIFEST] = api.encoded(api.generate(head))
        self.assertFalse(api.compare_readers(base, head)[-1])
        base.revision = "d" * 40
        self.assertTrue(api.compare_readers(base, head)[-1])
        base.revision = api.BASELINE
        head.data["src/lib.rt"] = "pub fn f() -> u8 { 1 }"
        head.data[api.MANIFEST] = api.encoded(api.generate(head))
        self.assertTrue(api.compare_readers(base, head)[-1])

    def test_manifest_validation_and_report_never_claim_unsupported_unchanged(self):
        m = self.manifest("pub fn f() {}")
        self.assertEqual(api.parse_json(api.encoded(m)), m)
        with self.assertRaises(api.InventoryError):
            api.parse_json('{"a":1,"a":2}')
        with self.assertRaises(api.InventoryError):
            api.validate_manifest(dict(m, schema_version=99))
        base = MemoryReader("pub fn f() {}")
        head = MemoryReader("pub macro unknown;", revision="c" * 40)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report"
            md, ok = api.report_check(base, head, output)
            self.assertFalse(ok)
            self.assertNotIn("No normalized declaration changes", md)
            self.assertEqual(json.loads((output / "changes.json").read_text())["status"],
                             "unsupported_or_invalid")


    def test_git_reader_exact_regular_blobs_and_candidate_worktree_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            def git(*args):
                return subprocess.check_output(["git", "-C", str(repo), *args], stderr=subprocess.DEVNULL, text=True).strip()
            def write(path, content):
                target = repo / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content)
            git("init", "-q")
            git("config", "user.name", "API fixture")
            git("config", "user.email", "api-fixture@example.invalid")
            reader = MemoryReader("pub fn f() -> u8 { 1 }")
            for path, content in reader.data.items():
                write(path, content)
            git("add", ".")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            write("src/lib.rt", "pub fn f() -> u16 { 1 }")
            git("add", "src/lib.rt")
            git("commit", "-qm", "candidate")
            head = git("rev-parse", "HEAD")
            # Deliberately change the working copy after committing.
            write("src/lib.rt", "pub fn fake() {}")
            old = api.generate(api.GitReader(repo, base))
            new = api.generate(api.GitReader(repo, head))
            self.assertIn("fang::f|fn", new["entries"])
            self.assertNotIn("fang::fake|fn", new["entries"])
            self.assertEqual(api.difference(old, new)[0]["classification"], "potentially_breaking")
            with self.assertRaises(api.InventoryError):
                api.GitReader(repo, head[:12])

            # Real Git tree modes, not a mock Reader: reject symlinks and
            # gitlinks without dereferencing their target or opening a checkout.
            git("restore", "src/lib.rt")
            (repo / "src/link.rt").symlink_to("lib.rt")
            git("add", "src/link.rt")
            git("commit", "-qm", "symlink")
            with self.assertRaisesRegex(api.InventoryError, "nonregular"):
                api.GitReader(repo, git("rev-parse", "HEAD"))
            git("rm", "-q", "src/link.rt")
            git("update-index", "--add", "--cacheinfo", "160000," + base + ",src/link.rt")
            git("commit", "-qm", "gitlink")
            with self.assertRaisesRegex(api.InventoryError, "nonregular"):
                api.GitReader(repo, git("rev-parse", "HEAD"))
            git("update-index", "--force-remove", "src/link.rt")
            write("src/orphan.rt", "pub fn orphan() {}")
            git("add", "src/orphan.rt")
            git("commit", "-qm", "orphan")
            with self.assertRaisesRegex(api.InventoryError, "undeclared"):
                api.generate(api.GitReader(repo, git("rev-parse", "HEAD")))
            git("rm", "-q", "src/orphan.rt")
            write("src/bad name.rt", "pub fn bad() {}")
            git("add", "src/bad name.rt")
            git("commit", "-qm", "bad path")
            with self.assertRaisesRegex(api.InventoryError, "unsupported tracked path"):
                api.GitReader(repo, git("rev-parse", "HEAD"))
            git("rm", "-q", "src/bad name.rt")
            write("src/lib.rt", " " * (api.MAX_FILE + 1))
            git("add", "src/lib.rt")
            git("commit", "-qm", "oversize")
            with self.assertRaisesRegex(api.InventoryError, "exceeds byte bound"):
                api.generate(api.GitReader(repo, git("rev-parse", "HEAD")))

    def test_pin_mismatch_and_strict_schema_type(self):
        reader = MemoryReader("pub fn f() {}")
        m = api.generate(reader)
        with self.assertRaises(api.InventoryError):
            api.validate_manifest(dict(m, schema_version=True))
        reader.data[api.PIN_CHECKS[1]] = reader.data[api.PIN_FILE].replace("b" * 40, "c" * 40)
        with self.assertRaisesRegex(api.InventoryError, "inconsistent pinned"):
            api.generate(reader)


if __name__ == "__main__":
    unittest.main()
