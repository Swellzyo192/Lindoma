"""Neutral bounded corpus; compare real policy at the same configured rule count."""
from __future__ import annotations
import asyncio
import json
import math
import platform
import os
import tempfile
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import Mock
from lindoma.core.message_filters import FilterSettings, MessageFilter
from lindoma.core.runtime import SimpleModeController
from lindoma.user_paths import UserDataPaths, apply_user_paths

def settings(words: list[str], mode: str) -> FilterSettings:
    opts={"match_disguised_words": mode!="off"}
    if hasattr(FilterSettings(), "match_extended_disguises"):
        opts.update(match_extended_disguises=mode in ("enhanced", "strict"),
                    match_whole_script_disguises=mode=="strict")
    return FilterSettings(swear_words=words,cooldown_seconds=0,**opts)

def measure(samples: list[float]) -> dict[str, float | int]:
    ordered=sorted(samples)
    return {"n":len(samples),"p50_ms":round(ordered[math.ceil(len(samples)*.5)-1],4),
            "p95_ms":round(ordered[math.ceil(len(samples)*.95)-1],4)}

def main() -> None:
    modes=["off","basic"] + (["enhanced","strict"] if hasattr(FilterSettings(),"match_extended_disguises") else [])
    corpus=[
        ("ru","тест","т"+"e"+"ст"),
        ("ru_full","тест","tect"),
        ("reverse","COPE","C\u041ePE"),
        ("reverse_full","COPE","\u0421\u041e\u0420\u0415"),
        ("spaced","маяк","м а я к"),
        ("separator","marker","mar_ker"),
        ("leet","marker","m4rker"),
        ("stretched","marker","maaarker"),
        ("latin_accent","cafÉ","\u0441afé"),
        ("benign","тест","normal mixed chat 120 FPS"),
    ]
    rows=[]
    for label, rule, marker in corpus:
        for mode in modes:
            policy=settings([rule],mode)
            checked=MessageFilter(policy).check_content(marker,platform="test_chat")
            ctrl=SimpleModeController(platform="twitch", filter_settings=policy)
            ctrl._log=Mock()
            q=asyncio.Queue()
            ctrl._make_handler(q)(SimpleNamespace(user="fixture",message=marker))
            rows.append({"label":label,"rule":rule,"marker":marker,"mode":mode,
                         "test_chat_policy":checked.action,"live_queued":not q.empty()})
    result=[]
    for size in (500,4096):
        for count in (1,1000):
            words=["marker"]+[f"term{chr(97+i//676)}{chr(97+(i//26)%26)}{chr(97+i%26)}" for i in range(count-1)]
            for kind,pattern in (("ordinary","hello привет weekend 120 FPS coffee water "),("separator","m.a.y.a m-a-y-a m a y a 120 m4ya ")):
                text=(pattern*((size//len(pattern))+1))[:size]
                checkers={mode:MessageFilter(settings(words,mode)) for mode in modes}
                samples={mode:[] for mode in modes}
                deltas={mode:[] for mode in modes if mode!="off"}
                n=100 if size==500 else 40
                for policy in checkers.values():
                    assert policy.check_content(text,platform="test_chat").action=="keep"
                for i in range(n):
                    times={}
                    for mode in (modes if i%2==0 else list(reversed(modes))):
                        t=time.perf_counter_ns()
                        verdict=checkers[mode].check_content(text,platform="test_chat")
                        times[mode]=(time.perf_counter_ns()-t)/1e6
                        assert verdict.action=="keep"
                        samples[mode].append(times[mode])
                    for mode in deltas:
                        deltas[mode].append(times[mode]-times["off"])
                result.append({"chars":size,"rules":count,"corpus":kind,
                               "absolute":{mode:measure(values) for mode,values in samples.items()},
                               "paired_increment":{mode:measure(values) for mode,values in deltas.items()}})
    cpu=next((line.split(":",1)[1].strip() for line in open("/proc/cpuinfo",encoding="utf-8") if line.startswith("model name")),"unknown")
    print(json.dumps({"commit":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                      "tree":subprocess.check_output(["git","rev-parse","HEAD^{tree}"],text=True).strip(),
                      "cpu":cpu,"python":platform.python_version(),"fixtures":rows,"timing":result},ensure_ascii=False,indent=2))
if __name__=="__main__":
    os.environ["LINDOMA_EDGE_CATALOG_REFRESH"] = "0"
    with tempfile.TemporaryDirectory() as temporary:
        apply_user_paths(UserDataPaths(root=Path(temporary), portable=True))
        main()
