"""Finite #536 diagnostic controls; execute only in hosted CI."""
import argparse
import copy
import importlib.util
import io
import json
import os
import sys
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("rss_diagnostic",HERE/"rss_diagnostic.py")
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
ci_spec=importlib.util.spec_from_file_location("rss_ci",HERE/"rss_ci.py")
ci=importlib.util.module_from_spec(ci_spec);ci_spec.loader.exec_module(ci)

def mapping(start,end,permissions,device,inode,name,rss=4):
    return (f"{start:x}-{end:x} {permissions} 00000000 {device} {inode} {name}\n"
            f"Size: {(end-start)//1024} kB\nRss: {rss} kB\nPss: {rss} kB\n"
            "Anonymous: 0 kB\nPrivate_Dirty: 0 kB\n")

def raw_fixture():
    return {"elapsed_ns":100,"connections":1,"latency_ns":[10,20],"errors":[]}

def phase_fixture():
    return {"status":"passed","successes":2,"errors":0,"unattempted":0,"connections":1,
            "client_exit_code":0,"latency_ms":{"p50":10/1e6,"p95":20/1e6,"p99":20/1e6},
            "requests_per_second":2e9/100}

def sample(rep,arm):
    head=arm.startswith("head");peak=100+(10 if head else 0)
    status={"VmRSS":peak,"VmHWM":peak,"RssAnon":peak-40,"RssFile":40,"RssShmem":0}
    rollup={k:None for k in m.ROLLUP}
    rollup["Rss"]=peak;rollup["Pss"]=peak-1
    return {"repetition":rep,"framework":arm,"status":"passed","server_peak_rss_bytes":{"value":peak},
            "memory":{phase:{"status_memory_bytes":status,"smaps_rollup_bytes":rollup,
                                "supervisor_and_both_cohort_masks_verified":True} for phase in m.PHASES},
            "actual_executable_before":True,"actual_executable_after":True,
            "cgroup_membership":{"status":"known-equal-stable"},
            "fresh_block_images":{"status":"fresh-exact-copies","same_arm_previous_inode_reused":0,
                                  "common_client_unchanged":True},
            "warm_cohort_activity":{"threads_with_positive_ticks":2},
            "measured_cohort_activity":{"threads_with_positive_ticks":3}}

class RSSDiagnostic(unittest.TestCase):
    def test_exact_build_archive_members(self):
        def bundle(omit=None,extra=None,linked=None):
            stream=io.BytesIO()
            with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_STORED) as archive:
                for name in sorted(ci.MEMBERS):
                    if name==omit:continue
                    member=zipfile.ZipInfo(name)
                    if name==linked:member.external_attr=0o120777<<16
                    archive.writestr(member,("synthetic-value:"+name).encode())
                if extra:archive.writestr(extra,b"unexpected")
            return stream.getvalue()
        with tempfile.TemporaryDirectory() as work:
            root=Path(work)
            data=bundle();files=ci.extract(data,root/"good")
            self.assertEqual(set(files),ci.MEMBERS)
            self.assertEqual((root/"good/images/client").read_bytes(),b"synthetic-value:images/client")
            for n,bad in enumerate((bundle(omit="build.json"),bundle(extra="../outside"),
                                    bundle(extra="images/base-1"),bundle(linked="images/client"))):
                with self.assertRaises(ValueError):ci.extract(bad,root/f"bad-{n}")
            # ZipInfo truncates a NUL-containing original member name.
            # Corrupt both local/central names without changing lengths,
            # member content or CRC, and omit the ordinary manifest member.
            odd=bundle(omit="build.json",extra="build.jsonZsuffix")
            self.assertEqual(odd.count(b"build.jsonZsuffix"),2)
            odd=odd.replace(b"build.jsonZsuffix",b"build.json\x00suffix")
            with self.assertRaises(ValueError):ci.extract(odd,root/"bad-nul")
            damaged=bytearray(data);needle=b"synthetic-value:build.json"
            start=data.index(needle);damaged[start]^=1
            with self.assertRaises(zipfile.BadZipFile):ci.extract(bytes(damaged),root/"bad-crc")

    def test_exact_build_log_witnesses(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work)
            bindir="/home/runner/work/_temp/controlled-bin"
            digest=lambda k,name:m.ORIGINAL_BINARIES[k]["sha256"]+"  "+bindir+"/"+name+"\n"
            go=("RSS_GO_BUILD_BEGIN\n"+"go version go1.26.12 linux/amd64\n"+
                "ok  \tcommand-line-arguments\t0.131s\n"+digest("client","client")+"RSS_GO_BUILD_OK\n")
            envelopes=[]
            for side,revision,actions in (("base",m.BASE,65),("head",m.HEAD,13)):
                suffix=f"revision={revision} tree={m.TREES[side]}\n"
                envelopes.append("RSS_SERVER_BUILD_BEGIN "+suffix+"bazel 9.3.1\n"+
                    "[62 / 65] Checking the theorem of @fang//:fang.tests; 116s disk-cache\n"+
                    "INFO: Found 1 target...\nTarget //:fang_server up-to-date:\n  bazel-bin/fang_server\n"+
                    "INFO: Elapsed time: 160.561s, Critical Path: 124.21s\n"+
                    "INFO: 13 processes: 52 action cache hit, 2 internal, 11 processwrapper-sandbox.\n"+
                    f"INFO: Build completed successfully, {actions} total actions\n"+
                    "INFO: \n"+digest(side,revision)+"RSS_SERVER_BUILD_OK "+suffix)
            fang="".join(envelopes)
            def attempt(g,f,expected=bindir):
                (root/"go-build.log").write_text(g);(root/"fang-build.log").write_text(f)
                return ci.check_logs(root,expected)
            self.assertEqual(set(attempt(go,fang)),ci.LOG_NAMES)
            self.assertEqual(set(attempt(go,fang,expected=None)),ci.LOG_NAMES)
            # Actual first invocation on a cold hosted Bazelisk installation,
            # job160243684634. The literal pinned download line is allowed
            # once, at the base version preface only, not as compiler output.
            download=("2026/12/25 18:54:48 Downloading "
                      "https://releases.bazel.build/9.3.1/release/bazel-9.3.1-linux-x86_64...\n")
            version="bazel 9.3.1\n"
            cold=fang.replace(version,download+version,1)
            self.assertEqual(set(attempt(go,cold)),ci.LOG_NAMES)
            self.assertEqual(set(attempt(go,cold.replace("2026/12/25 18:54:48","2027/01/02 00:01:02",1))),
                             ci.LOG_NAMES)
            wrong=(download.replace("9.3.1","9.3.2"),download.replace("linux-x86_64","linux-arm64"),
                   download.replace("releases.bazel.build","untrusted.example.invalid"),
                   download.replace("https://","http://"),download.replace("18:54:48","24:54:48"),
                   download.replace("2026/12/25","2026/02/31"),download.replace("2026/12/25","2026/2/5"),
                   download.replace("18:54:48 ","18:54:48  "),download.rstrip()+" extra\n")
            for bad in wrong:
                with self.assertRaises(ValueError):attempt(go,fang.replace(version,bad+version,1))
            for bad in (fang.replace(version,download+download+version,1),
                        fang.replace(version,version+download,1),
                        envelopes[0]+envelopes[1].replace(version,download+version,1),
                        download+fang,fang+download,
                        cold.replace(version,version+download,1),
                        fang.replace("INFO: Found 1 target...",download+"INFO: Found 1 target...",1)):
                with self.assertRaises(ValueError):attempt(go,bad)

            for bad in (go.replace("RSS_GO_BUILD_OK","RSS_GO_BUILD_NO"),
                        go.replace("ok  \tcommand-line-arguments\t0.131s\n",""),
                        go.replace("0.131s","(cached)"),go.replace("0.131s","00.131s"),
                        go.replace("command-line-arguments","other-package"),
                        go.replace("0.131s\n","0.131s\nFAIL\n"),
                        go.replace("go version go1.26.12 linux/amd64\n","")+
                            "go version go1.26.12 linux/amd64\n",
                        go.replace("/controlled-bin/client","/controlled-bin/not-client"),
                        go.replace("/controlled-bin/client","//controlled-bin/client"),
                        go.replace("  "+bindir," "+bindir),
                        go+"github_pat_synthetic-refusal-marker\n",go.replace("\n","\r\n")):
                with self.assertRaises(ValueError):attempt(bad,fang)
            terminal="INFO: Build completed successfully, 65 total actions\n"
            target="Target //:fang_server up-to-date:\n  bazel-bin/fang_server\n"
            base_hash=digest("base",m.BASE)
            for bad in (fang.replace(terminal,"",1),fang.replace(terminal,terminal*2,1),
                        fang.replace(terminal,"INFO: Build completed successfully, 065 total actions\n",1),
                        fang.replace(terminal,"INFO: Build completed successfully, 0 total actions\n",1),
                        fang.replace(terminal,"INFO: Build completed successfully, 65 total actions extra\n",1),
                        fang.replace(target,"",1),fang.replace(target,terminal+target,1),
                        fang.replace(terminal,target+terminal,1),fang.replace(terminal,terminal+"[65 / 65] ERROR: failed\n",1),
                        fang.replace(target,"[62 / 65] FATAL: failed\n"+target,1),
                        fang.replace(target,"ERROR: build failed\n"+target,1),
                        fang.replace(terminal,"Build did NOT complete successfully\n"+terminal,1),
                        fang.replace(terminal,terminal+"unexpected extra line\n",1),
                        fang.replace(base_hash,base_hash*2,1),fang.replace(base_hash,digest("base",m.HEAD),1),
                        fang.replace(base_hash,base_hash.replace(bindir,"/other/controlled-bin"),1),
                        envelopes[1]+envelopes[0],fang.replace("bazel 9.3.1","bazel 9.3.0",1),
                        fang.replace("INFO: Found 1 target...","INFO: Found 1 target...\n"+terminal,1)):
                with self.assertRaises(ValueError):attempt(go,bad)
            with self.assertRaises(ValueError):attempt(go,fang,expected="/other/controlled-bin")

    def test_seal_refusal_reports_only_fixed_phase(self):
        raw_marker="synthetic-private-log-or-path-marker"
        with patch.object(ci.d,"hosted",side_effect=ValueError(raw_marker)):
            with self.assertRaises(ci.SealRefusal) as failure:ci.manifest(None)
        self.assertEqual(ci.refusal_message("seal-build",failure.exception),
                         "RSS_CI_EVIDENCE_REFUSED stage=seal-build phase=hosted-checkout kind=SealRefusal")
        self.assertNotIn(raw_marker,str(failure.exception))
        self.assertNotIn(raw_marker,ci.refusal_message("seal-build",ValueError(raw_marker)))
        self.assertIn("phase=unknown",ci.refusal_message("seal-build",ci.SealRefusal(raw_marker)))
        self.assertNotIn(raw_marker,ci.refusal_message(raw_marker,ci.SealRefusal(raw_marker)))
        # Later stage fixture: stub only preceding trusted checks, then
        # deliberately refuse log validation; no compilation is performed.
        with tempfile.TemporaryDirectory() as work:
            root=Path(work);bundle=root/"bundle";bundle.mkdir();(bundle/"images").mkdir()
            for name in ci.LOG_NAMES:(bundle/name).write_text("synthetic-log\n")
            for name in ("run.json","jobs.json"):(root/name).write_text("{}\n")
            env={"GITHUB_SHA":"b"*40,"RATTLE_COMMIT":ci.RATTLE,"RUNNER_TEMP":str(root)}
            identity={"event":"pull_request","run_head_sha":"b"*40,"base_sha":"d"*40}
            args=argparse.Namespace(repo=root,bundle=bundle,run_meta=root/"run.json",jobs_meta=root/"jobs.json")
            with patch.dict(os.environ,env,clear=True), \
                 patch.object(ci.d,"hosted",return_value=("8","1")), \
                 patch.object(ci.d,"git",side_effect=[b"a"*40,b"b"*40]), \
                 patch.object(ci,"run_identity",return_value=identity), \
                 patch.object(ci,"event_checkout"), \
                 patch.object(ci.subprocess,"check_output",side_effect=[b"bazel 9.3.1\n",b"go1.26.12\n"]), \
                 patch.object(ci,"check_logs",side_effect=ValueError(raw_marker)):
                with self.assertRaises(ci.SealRefusal) as failure:ci.manifest(args)
            message=ci.refusal_message("seal-build",failure.exception)
            self.assertEqual(message,"RSS_CI_EVIDENCE_REFUSED stage=seal-build phase=build-logs kind=SealRefusal")
            self.assertNotIn(raw_marker,message)

    def build_metadata(self,manual=False):
        api_repo={"full_name":ci.REPO,"id":ci.REPO_ID}
        ref_repo={"id":ci.REPO_ID,"url":ci.REPO_URL,"name":"Rattle-Fang"}
        head_ref="master" if manual else "diagnostic/rss"
        pulls=[] if manual else [{"number":5,"url":ci.REPO_URL+"/pulls/5",
            "head":{"ref":head_ref,"sha":"b"*40,"repo":dict(ref_repo)},
            "base":{"ref":"master","sha":"d"*40,"repo":dict(ref_repo)}}]
        artifact={"id":7,"expired":False,"name":"fang-rss-diagnostic-build-8-1","digest":"sha256:"+"a"*64,
                  "size_in_bytes":100,"workflow_run":{"id":8,"head_sha":"b"*40,"head_branch":head_ref,
                  "repository_id":ci.REPO_ID,"head_repository_id":ci.REPO_ID},"archive_download_url":
                  ci.REPO_URL+"/actions/artifacts/7/zip"}
        run={"id":8,"run_attempt":1,"repository":dict(api_repo),"head_repository":dict(api_repo),"path":ci.WORKFLOW,
             "event":"workflow_dispatch" if manual else "pull_request","status":"completed","conclusion":"success",
             "head_sha":"b"*40,"head_branch":head_ref,"pull_requests":pulls}
        jobs={"total_count":1,"jobs":[{"id":9,"name":ci.JOB,"status":"completed","conclusion":"success",
             "run_id":8,"run_attempt":1,"head_sha":"b"*40,"head_branch":head_ref,
             "steps":[{"name":step,"status":"completed","conclusion":"success","number":i+1}
                      for i,step in enumerate(ci.STEPS)]}]}
        return artifact,run,jobs

    def test_actual_build_metadata_origin(self):
        artifact,run,jobs=self.build_metadata()
        with tempfile.TemporaryDirectory() as temp,patch.object(ci.d,"hosted",return_value=("10","1")):
            root=Path(temp)
            def attempt(a,r,j,n):
                for name,value in (("a",a),("r",r),("j",j)):
                    (root/name).write_bytes(m.canonical(value))
                args=argparse.Namespace(artifact_meta=root/"a",run_meta=root/"r",jobs_meta=root/"j",
                     output=root/f"out-{n}",build_run="8",build_attempt="1",artifact_id="7",
                     archive_sha256="a"*64,receipt_sha256="c"*64)
                ci.metadata(args)
                return json.loads(args.output.read_text())
            got=attempt(artifact,run,jobs,0)
            self.assertEqual(got["job_id"],9)
            self.assertEqual((got["pr_number"],got["head_ref"],got["base_ref"],got["base_sha"],got["workflow_ref"]),
                             (5,"diagnostic/rss","master","d"*40,"refs/pull/5/merge"))
            got=attempt(*self.build_metadata(manual=True),-1)
            self.assertEqual((got["pr_number"],got["head_ref"],got["base_ref"],got["base_sha"],got["workflow_ref"]),
                             (None,"master",None,None,"refs/heads/master"))
            changes=(lambda a,r,j:a.update(id=6),lambda a,r,j:a.update(digest="sha256:"+"d"*64),
                     lambda a,r,j:r.update(run_attempt=2),lambda a,r,j:r.update(event="push"),
                     lambda a,r,j:r["head_repository"].update(full_name="other/repo"),
                     lambda a,r,j:r["repository"].update(id=11),
                     lambda a,r,j:r.update(path=ci.WORKFLOW+"@refs/heads/wrong"),
                     lambda a,r,j:r.update(pull_requests=[]),
                     lambda a,r,j:r["pull_requests"].append(copy.deepcopy(r["pull_requests"][0])),
                     lambda a,r,j:r["pull_requests"][0]["base"].update(ref="elsewhere"),
                     lambda a,r,j:r["pull_requests"][0]["base"]["repo"].update(id=11),
                     lambda a,r,j:r["pull_requests"][0]["head"].update(sha="e"*40),
                     lambda a,r,j:r["pull_requests"][0]["head"].update(ref="elsewhere"),
                     lambda a,r,j:r["pull_requests"][0].update(number=6),
                     lambda a,r,j:a["workflow_run"].update(head_branch="other"),
                     lambda a,r,j:j.update(total_count=2),
                     lambda a,r,j:j["jobs"][0].update(run_id=10),
                     lambda a,r,j:j["jobs"][0].update(run_attempt=2),
                     lambda a,r,j:j["jobs"][0].update(head_sha="e"*40),
                     lambda a,r,j:j["jobs"][0].update(head_branch="other"),
                     lambda a,r,j:j["jobs"][0].update(id=True),
                     lambda a,r,j:j["jobs"][0]["steps"][0].update(conclusion="skipped"),
                     lambda a,r,j:j["jobs"][0]["steps"][0].update(number=2),
                     lambda a,r,j:j["jobs"][0]["steps"].pop())
            for n,change in enumerate(changes,1):
                a,r,j=copy.deepcopy((artifact,run,jobs));change(a,r,j)
                with self.assertRaises(ValueError):attempt(a,r,j,n)

    def test_in_progress_build_event_binding(self):
        for manual in (False,True):
            _,run,jobs=self.build_metadata(manual=manual)
            run.update(status="in_progress",conclusion=None)
            job=jobs["jobs"][0];job.update(status="in_progress",conclusion=None)
            job["steps"][5].update(status="in_progress",conclusion=None)
            job["steps"][6].update(status="queued",conclusion=None)
            identity=ci.run_identity(run,jobs,"8","1",False)
            with self.assertRaises(ValueError):ci.run_identity(run,jobs,"8","1",True)
            repo={"full_name":ci.REPO,"id":ci.REPO_ID}
            head_ref=identity["head_ref"]
            if manual:
                payload={"repository":dict(repo),"ref":"refs/heads/master","inputs":{"stage":"build"}}
                workflow_sha=identity["run_head_sha"]
            else:
                payload={"action":"labeled","label":{"name":"rss-diagnostic-build"},"repository":dict(repo),
                    "number":5,"pull_request":{"number":5,"state":"open",
                    "head":{"repo":dict(repo),"ref":head_ref,"sha":identity["run_head_sha"]},
                    "base":{"repo":dict(repo),"ref":"master","sha":identity["base_sha"]}}}
                workflow_sha="e"*40
            with tempfile.TemporaryDirectory() as temp:
                root=Path(temp);event=root/"event.json";event.write_bytes(m.canonical(payload))
                env={"GITHUB_EVENT_NAME":identity["event"],"GITHUB_REF":identity["workflow_ref"],
                    "GITHUB_JOB":"build","GITHUB_REPOSITORY_ID":str(ci.REPO_ID),"GITHUB_EVENT_PATH":str(event)}
                if not manual:env.update(GITHUB_HEAD_REF=head_ref,GITHUB_BASE_REF="master")
                raw_commit=("tree "+"a"*40+"\n"+
                    "parent "+"d"*40+"\nparent "+"b"*40+"\nauthor synthetic\n\nmessage").encode()
                with patch.dict(os.environ,env,clear=True),patch.object(ci.d,"git",return_value=raw_commit):
                    ci.event_checkout(root,identity,workflow_sha)
                    bad=copy.deepcopy(payload)
                    if manual:bad["inputs"]["stage"]="sample"
                    else:bad["pull_request"]["base"]["sha"]="c"*40
                    event.write_bytes(m.canonical(bad))
                    with self.assertRaises(ValueError):ci.event_checkout(root,identity,workflow_sha)
                    event.write_bytes(m.canonical(payload))
                    with patch.dict(os.environ,{"GITHUB_JOB":"sample"}):
                        with self.assertRaises(ValueError):ci.event_checkout(root,identity,workflow_sha)
                    if not manual:
                        with patch.object(ci.d,"git",return_value=raw_commit.replace(b"d"*40,b"f"*40)):
                            with self.assertRaises(ValueError):ci.event_checkout(root,identity,workflow_sha)
                    else:
                        with self.assertRaises(ValueError):ci.event_checkout(root,identity,"f"*40)

    def test_build_only_label_identity(self):
        def repo():return {"full_name":"hvckfy/Rattle-Fang"}
        event={"action":"labeled","label":{"name":"rss-diagnostic-build"},"repository":repo(),
               "pull_request":{"state":"open","head":{"repo":repo()},"base":{"repo":repo(),"ref":"master"}}}
        self.assertTrue(m.labeled_build_event(event))
        for change in (lambda r:r.update(action="opened"),
                       lambda r:r["label"].update(name="rss-diagnostic-sample"),
                       lambda r:r["pull_request"]["head"]["repo"].update(full_name="other/fork"),
                       lambda r:r["pull_request"]["base"].update(ref="elsewhere"),
                       lambda r:r["pull_request"].update(state="closed")):
            bad=copy.deepcopy(event);change(bad)
            self.assertFalse(m.labeled_build_event(bad))

    def test_exact_origin(self):
        approval={"origin":m.ORIGIN,"binaries":m.ORIGINAL_BINARIES,
                  "strict_proof":{"run":"9","attempt":"1","id":"8","sha256":"a"*64}}
        self.assertEqual(m.verify_origin(approval),approval)
        for change in (lambda r:r["binaries"]["base"].update(bytes=1),
                       lambda r:r["origin"].update(run="0"),
                       lambda r:r["strict_proof"].update(id="01"),
                       lambda r:r["strict_proof"].update(sha256="b")):
            bad=copy.deepcopy(approval);change(bad)
            with self.assertRaises(ValueError):m.verify_origin(bad)
        self.assertFalse(m.STRICT_REVIEWED) # pending this exact private source snapshot

    def test_one_balanced_cell(self):
        order=list(m.schedule());self.assertEqual(len(order),m.REPS*4)
        self.assertEqual(len(set(order)),len(order))
        for square in range(m.REPS//4):
            rows=[a for r,a in order if square*4<r<=(square+1)*4]
            for i in range(4):self.assertEqual(set(rows[i::4]),set(m.ARMS))
        self.assertEqual(m.paired({"base-1":4,"head-1":8,"base-2":6,"head-2":10}),
                         {"base_AA":2,"head_AA":2,"head_base_AB":4})
        self.assertIsNone(m.paired({"base-1":None,"head-1":8,"base-2":6,"head-2":10}))

    def test_exact_map_categories(self):
        # Same printed path with distinct inode is not the measured ELF.
        good=mapping(0x1000,0x2000,"r-xp","00:01",42,"/private/source/elf")
        good+=mapping(0x2000,0x3000,"rw-p","00:01",42,"/private/source/elf")
        good+=mapping(0x3000,0x4000,"r-xp","00:01",43,"/private/source/elf")
        good+=mapping(0x4000,0x5000,"rw-p","00:00",0,"",0)
        groups,layout=m.smaps_groups(good,(0,1),42)
        self.assertEqual(groups["exe-rx"]["Rss"],4096)
        self.assertEqual(groups["exe-rw"]["Rss"],4096)
        self.assertEqual(groups["other-file-device"]["Rss"],4096)
        self.assertEqual(groups["anonymous-private"]["Rss"],0)
        self.assertNotIn("/private/source/elf",json.dumps(groups))
        self.assertEqual(len(layout),4) # internal only
        for bad in (good+mapping(0x3000,0x4000,"rw-p","00:00",0,""),
                    good.replace("Rss: 4 kB\n","Rss: 4 kB\nRss: 4 kB\n",1),
                    good.replace("Rss: 4 kB","Rss: 4 MB",1),
                    good.replace("Pss: 4 kB","Pss: 5 kB",1),
                    good.replace("Size: 4 kB","Size: 9 kB",1),
                    good.replace("Anonymous: 0 kB\n","",1)):
            with self.assertRaises(ValueError):m.smaps_groups(bad,(0,1),42)

    def test_raw_validation(self):
        raw=raw_fixture();summary=phase_fixture()
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"raw.json"
            path.write_bytes(m.canonical(raw))
            self.assertEqual(m.raw_phase(path,2,1,summary),path.read_bytes())
            for key,value in (("elapsed_ns",True),("connections",1.0),("latency_ns",[0,20]),
                              ("latency_ns",[10,101]),("latency_ns",[10]),("errors",["private raw text"])):
                bad=dict(raw);bad[key]=value;path.write_bytes(m.canonical(bad))
                with self.assertRaises(ValueError):m.raw_phase(path,2,1,summary)
            path.write_text('{"elapsed_ns":100,"elapsed_ns":101,"connections":1,"latency_ns":[10,20],"errors":[]}')
            with self.assertRaises(ValueError):m.raw_phase(path,2,1,summary)

    def test_stable_cohort(self):
        before={("1",9):(0,0,1,2,None),("2",9):(0,0,1,1,None)}
        after=copy.deepcopy(before);after[("1",9)]=(0,0,3,4,None)
        self.assertEqual(m.activity(before,after),
                         {"cohort":2,"threads_with_positive_ticks":1,"total_ticks":4,"minimum":0,"maximum":4})
        del after[("2",9)]
        with self.assertRaises(ValueError):m.activity(before,after)
        self.assertEqual(m.mask("Cpus_allowed_list:\t0-3\n"),[0,1,2,3])
        with self.assertRaises(ValueError):m.mask("Cpus_allowed_list:\t0,0\n")

    def test_cgroup_membership_and_privacy(self):
        v2=m.cgroup_membership("0::/slice/work\n")
        self.assertEqual(v2,((0,(),"/slice/work"),))
        mixed="5:cpu,cpuacct:/work\n4:name=systemd:/root\n0::/\n"
        self.assertEqual(m.cgroup_membership(mixed),m.cgroup_membership("\n".join(mixed.splitlines()[::-1])))
        for bad in ("0:cpu:/\n","1::/\n","0::/../a\n","0:://a\n","0::/a/\n",
                    "0::/\n0::/other\n","1:cpu:/\n2:cpu:/other\n","1:cpu,cpu:/\n","01:cpu:/\n"):
            with self.assertRaises(ValueError):m.cgroup_membership(bad)
        a=("cgroup:[123]",v2);b=("cgroup:[123]",m.cgroup_membership("0::/other\n"))
        c=("cgroup:[321]",v2)
        good=m.cgroup_envelope(a,a,a,a,a,a)
        self.assertEqual(good["status"],"known-equal-stable")
        self.assertNotIn("/slice/work",json.dumps(good))
        self.assertNotIn("cgroup:[123]",json.dumps(good))
        unavailable=m.cgroup_envelope(a,a,a,None,a,a)
        self.assertEqual(unavailable["status"],"unavailable")
        self.assertIsNone(unavailable["same_after"])
        for bad in (m.cgroup_envelope(a,b,b,b,b,b),m.cgroup_envelope(a,a,a,a,c,a),
                    m.cgroup_envelope(a,a,a,a,a,b)):
            self.assertEqual(bad["status"],"known-mismatch")
        class Fake:
            def bounded_text(self,path,maximum):return path.read_text()
        with tempfile.TemporaryDirectory() as work:
            proc=Path(work);root=proc/"self";(root/"ns").mkdir(parents=True)
            (root/"ns/cgroup").symlink_to("cgroup:[123]");(root/"cgroup").write_text("0::/slice/work\n")
            self.assertEqual(m.cgroup_identity("self",Fake(),proc),a)
            (root/"cgroup").unlink()
            self.assertIsNone(m.cgroup_identity("self",Fake(),proc))

    def test_bracketing_worker_mask(self):
        class Fake:
            def bounded_text(self,path,maximum):
                return ("Cpus_allowed_list: 0-3\n" if path.name=="status" else "stat")
            def stat_fields(self,text):return {"start_ticks":9}
        f=Fake();cohort={("1",9),("2",9)}
        self.assertTrue(m.observed_affinity(7,cohort,[0,1,2,3],f,Path("/unused"),lambda:[0,1,2,3]))
        with self.assertRaises(ValueError):
            m.observed_affinity(7,cohort,[0,1,2,3],f,Path("/unused"),lambda:[0,1])
        with self.assertRaises(ValueError):
            m.observed_affinity(7,{("1",8)},[0,1,2,3],f,Path("/unused"),lambda:[0,1,2,3])
        ticks=iter(([0,1,2,3],[0,1,2]))
        with self.assertRaises(ValueError):
            m.observed_affinity(7,cohort,[0,1,2,3],f,Path("/unused"),lambda:next(ticks))

    def test_pinned_helpers_restore_import_state(self):
        # The ordinary suite imports run.py before executing tests. A
        # permanent rebind makes patch("run.foo") miss those functions.
        # Exercise both existing and absent bindings, success and failure.
        missing=object();outer=sys.modules.get("run",missing);before=sys.path[:]
        prior_values=(object(),None,missing)
        try:
            for prior in prior_values:
                with self.subTest(present=prior is not missing,none=prior is None):
                    if prior is missing:sys.modules.pop("run",None)
                    else:sys.modules["run"]=prior
                    run,ctl,prof=m.helpers()
                    self.assertIs(ctl.run,run)
                    self.assertIsNot(run,prior)
                    self.assertTrue(callable(prof.snapshot))
                    self.assertIs(sys.modules.get("run",missing),prior)
                    self.assertEqual(sys.path,before)
                    real=m.import_module
                    for failed in ("rss_controlled","rss_fang_prof"):
                        def refuse(name,path):
                            if name==failed:
                                self.assertIsNot(sys.modules["run"],prior)
                                sys.path.insert(0,"synthetic-transient-path")
                                raise RuntimeError("synthetic pinned helper import refusal")
                            return real(name,path)
                        with patch.object(m,"import_module",side_effect=refuse):
                            with self.assertRaisesRegex(RuntimeError,"synthetic pinned helper import refusal"):
                                m.helpers()
                        self.assertIs(sys.modules.get("run",missing),prior)
                        self.assertEqual(sys.path,before)
        finally:
            sys.path[:]=before
            if outer is missing:sys.modules.pop("run",None)
            else:sys.modules["run"]=outer

    def test_actual_receipt_and_physical_renewal(self):
        # Finite harmless ELF-shaped bytes; not an executable fixture or a
        # substitute for the literal exact historical image identities.
        def image(extra):
            a=bytearray(64);a[:6]=b"\x7fELF\x02\x01";a[18:20]=b"\x3e\x00"
            return bytes(a)+extra
        orig={k:image(k.encode()) for k in ("base","head","client")}
        expected={k:m.identity(v) for k,v in orig.items()}
        with patch.object(m,"ORIGINAL_BINARIES",expected),tempfile.TemporaryDirectory() as work:
            root=Path(work)/"admitted";root.mkdir()
            for a in (*m.ARMS,"client"):
                path=root/a;path.write_bytes(orig[a.split("-")[0]]);path.chmod(0o755)
            receipt={"schema":1,"origin":m.ORIGIN,"base":m.BASE,"head":m.HEAD,"trees":m.TREES,
                     "binaries":expected,"provenance":{"kind":"original-byte-equivalent",
                         "original_recipe":m.ORIGINAL_INPUTS[".github/workflows/controlled-benchmark.yml"],
                         "strict_no_fallback":False},"admission_run":"9","admission_attempt":"1"}
            data=m.canonical(receipt);(root/"receipt.json").write_bytes(data)
            paths,_=m.verified_images(root,m.sha(data))
            with self.assertRaises(ValueError):m.verified_images(root,"a"*64)
            # Original helper must physically replace each same-arm file
            # while retaining the same generator, and reject hardlink alias.
            _,ctl,_=m.helpers();bins=Path(work)/"renew";bins.mkdir()
            immutable={"base":bins/m.BASE,"head":bins/m.HEAD}
            for k,p in immutable.items():p.write_bytes(orig[k]);p.chmod(0o755)
            (bins/"client").write_bytes(orig["client"]);(bins/"client").chmod(0o755)
            copies,first,renew=ctl.copy_builds(bins,{"base":m.BASE,"head":m.HEAD})
            old,_=m.fresh_copy_receipt(copies,first,immutable)
            # Reusing current physical copies is refused even with correct SHA.
            with self.assertRaises(ValueError):m.fresh_copy_receipt(copies,first,immutable,old)
            second=renew();new,receipt2=m.fresh_copy_receipt(copies,second,immutable,old)
            self.assertEqual(receipt2["same_arm_previous_inode_reused"],0)
            self.assertIs(receipt2["common_client_unchanged"],True)
            self.assertEqual(new["client"],old["client"])
            proc=Path(work)/"proc";fake=proc/"123";fake.mkdir(parents=True)
            (fake/"exe").symlink_to(copies["base-1"])
            self.assertTrue(m.actual_exe(123,copies["base-1"],proc))
            with self.assertRaises(ValueError):m.actual_exe(123,copies["base-2"],proc)
            # Copy an exact byte alias, not different data: still reject.
            (root/"base-2").unlink();os.link(root/"base-1",root/"base-2")
            with self.assertRaises(ValueError):m.verified_images(root,m.sha(data))
            (root/"base-2").unlink();(root/"base-2").write_bytes(orig["base"]);(root/"base-2").chmod(0o755)
            (root/"head-2").write_bytes(orig["base"])
            with self.assertRaises(ValueError):m.verified_images(root,m.sha(data))

    def test_missing_not_zero_or_ranked(self):
        rows=[sample(rep,arm) for rep,arm in m.schedule()]
        complete=m.summaries(rows)
        self.assertEqual(complete["complete_blocks"],m.REPS)
        self.assertEqual(complete["diagnostic_descriptive_deltas"]["after/status/VmRSS"]["descriptive"]["head_base_AB"]["median"],10)
        self.assertEqual(complete["diagnostic_descriptive_deltas"]["after/rollup/Pss_File"]["status"],
                         "unavailable-in-one-or-more-blocks")
        self.assertIs(complete["performance_ranking_allowed"],False)
        rows[-1]["cgroup_membership"]["status"]="unavailable"
        refused=m.summaries(rows)
        self.assertEqual(refused["complete_blocks"],m.REPS-1)
        self.assertEqual(refused["diagnostic_descriptive_deltas"],{})
        rows[-1]["cgroup_membership"]["status"]="known-equal-stable"
        rows.pop()
        incomplete=m.summaries(rows)
        self.assertEqual(incomplete["complete_blocks"],m.REPS-1)
        self.assertEqual(incomplete["diagnostic_descriptive_deltas"],{})
        self.assertIs(incomplete["performance_ranking_allowed"],False)

if __name__=="__main__":
    unittest.main()
