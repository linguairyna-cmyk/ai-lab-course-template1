"""The Toolkit approval record must accurately identify the interface that collected approval."""
import argparse
import importlib.util
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

SCRIPT=Path(__file__).resolve().parents[1]/"scripts"/"video_toolkit.py"
spec=importlib.util.spec_from_file_location("video_toolkit_approval_test",SCRIPT)
vt=importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)

def create_record(approval_source=None):
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        source=root/"source.mp4";source.write_bytes(b"synthetic fixture")
        subtitles=root/"subtitles.json"
        subtitles.write_text(json.dumps({"version":1,"language":"en","segments":[
            {"start":0.2,"end":1.2,"text":"Approval provenance test"}]}))
        approval=root/"approval.json"
        args=argparse.Namespace(source=str(source),subtitles=str(subtitles),approval=str(approval),
            no_subtitles=False,confirm_user_approval=True)
        if approval_source is not None: args.approval_source=approval_source
        with patch.object(vt,"probe_video",return_value={"duration_seconds":2.0}):
            vt.command_approve(args)
        return json.loads(approval.read_text())

def test_video_studio_ui_approval_has_correct_provenance():
    record=create_record("video_studio_ui")
    assert record["status"]=="SUBTITLES_APPROVED"
    assert record["approval_basis"]=="explicit_user_decision_in_AI_LAB_Video_Studio_UI"

def test_default_approval_provenance_remains_claude_code_chat():
    record=create_record()
    assert record["approval_basis"]=="explicit_user_decision_in_current_Claude_Code_chat"

def test_cli_exposes_approval_source_choice():
    args=vt.build_parser().parse_args(["approve","--source","source.mp4","--confirm-user-approval",
        "--approval-source","video_studio_ui","--no-subtitles"])
    assert args.approval_source=="video_studio_ui"
