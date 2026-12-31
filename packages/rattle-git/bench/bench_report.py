"""Pure reporting and independent literal expectations for the cold Git fixture."""

import math


CELL = "fresh_consumer_process"
SCOPE = {
    "wall_ms": "perf_counter elapsed from before process start through wait4 observation; includes process startup/open/read and exit",
    "cpu_ms": "wait4 consumer user + system CPU, including reaped children as accounted by the OS; not isolated Git CPU",
    "peak_rss_kib": "Linux wait4 ru_maxrss reported high-water; not simultaneous process-tree RSS or service memory",
    "git_execs": "successful Git execve records from separate untimed fixture validation, not a timed-sample counter",
    "storage": "fresh consumer process, not a cold OS filesystem cache, repeated open session, or service endpoint",
}

# Literal Git object identities independently derived from repositories.populate's
# deterministic synthetic bytes and its single-child nested tree, for both formats.
GOLDEN = {
    "sha1": (
        "489ce0f857e7634a0eb9f328265a3e91fad49f61",
        (
            ("empty", "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"),
            ("folder", "f79e4b89ed542465ea985caa9534c3b24dd95203"),
            ("limit", "9e0f96a2a253b173cb45b41868209a5d043e1437"),
            ("link", "78bc33729bacb569b76aaef40fec807af2ec1274"),
            ("overflow", "4d435148d93240e4d05d1e03e5fe5b84fe9a7a47"),
            ("payload", "506cd141ad4a679eee22d6a21dd267cca5734b92"),
        ),
    ),
    "sha256": (
        "3205f9dd34b2fb2eddf26374f0f8e6496b264fb609dc1a9dc1341a19e0f1357d",
        (
            ("empty", "473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813"),
            ("folder", "1616ae3191f56e8bb140e5237698efaf653e9ddce674704f44eb89274a4ebce7"),
            ("limit", "92aaa187c4af5cb6b2b7fc0266543d22a25e6ca036580b55c9dc7ab3f6693898"),
            ("link", "f1c46faa01322c2290e9e3119ce00b5b4cd6f534257279d71ce3fdd913810107"),
            ("overflow", "6887a9dc8f3cd681632c75e07d237cd9fd9e6579b3cd9fdd89b57b3c88be10f1"),
            ("payload", "9b9588f44b815826ab39dd51dc6f0a2c5e7fb378943ca8acfd87410af8c94290"),
        ),
    ),
}
TREE_META = {
    "empty": ("100644", "blob"), "folder": ("040000", "tree"),
    "limit": ("100644", "blob"), "link": ("120000", "blob"),
    "overflow": ("100644", "blob"), "payload": ("100644", "blob"),
}


def expected_stdout(algorithm, operation, first, tip, old):
    """The untimed consumer must match these exact ordinary fixture records."""
    known_old, tree = GOLDEN[algorithm]
    if old != known_old:
        raise ValueError("synthetic fixture old object differs")
    if operation == "tree":
        rows = ["6", *("\t".join((*TREE_META[name], oid, name)) for name, oid in tree)]
    elif operation == "log":
        rows = ["2", f"{tip}\tArchivist\t1700000000\tNext",
                f"{first}\tArchivist\t1700000000\tInitial"]
    elif operation == "blob":
        # The consumer additionally checks every byte against the known zero fixture.
        rows = [str(1 << 20)]
    else:
        raise ValueError("unknown fixture operation")
    return "\n".join(rows) + "\n"


def pair_row(index, order, values, *, revisions=False):
    """Preserve both raw measurements and actual execution order in one row."""
    expected = {"before", "after"} if revisions else {"forge", "package"}
    if len(order) != 2 or set(order) != expected or set(values) != set(order):
        raise ValueError("incomplete paired measurement")
    samples = {}
    for side in order:
        wall, cpu, rss = values[side]
        if not (math.isfinite(wall) and wall >= 0 and math.isfinite(cpu) and cpu >= 0
                and type(rss) is int and rss >= 0):
            raise ValueError("invalid measured resource value")
        samples[side] = dict(wall_ms=wall, cpu_ms=cpu, peak_rss_kib=rss)
    return dict(pair=index, order=list(order), samples=samples)


def summarize(results):
    # Same units and nearest-rank statistic as the original cold CSV.
    wall, cpu, rss = zip(*results)
    n = len(results)
    return dict(cpu_ms_op=sum(cpu) / n,
                p99_ms=sorted(wall)[math.ceil(n * .99) - 1],
                peak_rss_kib=max(rss))
