"""Windows probes for cowork-server PR 1055, run as the runner account.

Usage (from the cowork-server checkout, with its venv):
  python -I windows_probe.py <scenario> <project-dir> [extra]
  python -I windows_probe.py acl <path> [<path> ...]

Scenarios run the PR's real code with COWORK_PRIVATE_PROJECT_DIRS=true:
  instructions  PUT .anton/anton.md (project_files._write_project_file)
  memory        PUT project rules (MemoryService.update_memory_sync)
  harness       the harness sequence: pinned_dir + private_project_folder +
                anton Workspace.initialize(refuse_links=True), then
                _load_workspace_env_if_safe and _make_project_folder; the
                agent then writes .anton/artifacts/report/index.html
  anton-lesson  harness, then anton's Hippocampus.encode_lesson (appends to
                .anton/memory/lessons.md, as anton does in a turn)
Each prints one JSON line with the outcome and every ACE of .anton and the
files written (SID, type, flags, mask), plus each object's owner.
"""
from __future__ import annotations

import importlib
import json
import os
import pkgutil
import sys
import traceback
from pathlib import Path

os.environ.setdefault("COWORK_PRIVATE_PROJECT_DIRS", "true")
SCRATCH = Path(os.environ.get("PROBE_SCRATCH", r"C:\probe-scratch"))
os.environ.setdefault("COWORK_HOME", str(SCRATCH / "cowork-home"))
os.environ.setdefault("COWORK_PROJECTS_DIR", str(SCRATCH / "cowork-home" / "projects"))
os.environ.setdefault("COWORK_SHARED_DIR", str(SCRATCH / "cowork-home"))
Path(os.environ["COWORK_HOME"]).mkdir(parents=True, exist_ok=True)


def acl(path: Path) -> dict | None:
    import win32security as security

    try:
        descriptor = security.GetNamedSecurityInfo(
            str(path), security.SE_FILE_OBJECT,
            security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION,
        )
    except Exception as exc:  # report what Windows says
        return {"error": f"{type(exc).__name__}: {exc}"}
    owner = security.ConvertSidToStringSid(descriptor.GetSecurityDescriptorOwner())
    control = descriptor.GetSecurityDescriptorControl()[0]
    dacl = descriptor.GetSecurityDescriptorDacl()
    aces = []
    if dacl is not None:
        for i in range(dacl.GetAceCount()):
            ace = dacl.GetAce(i)
            (kind, flags), mask, sid = ace[0], ace[1], ace[-1]
            aces.append(f"{security.ConvertSidToStringSid(sid)} type={kind} flags=0x{flags:02x} mask=0x{mask:08x}")
    return {"owner": owner, "protected": bool(control & security.SE_DACL_PROTECTED), "null_dacl": dacl is None, "aces": aces}


def _db():
    from sqlalchemy.pool import StaticPool
    from sqlmodel import Session, SQLModel, create_engine

    import cowork.models
    from cowork.models.project import Project
    from cowork.services.projects import GENERAL_PROJECT, GENERAL_PROJECT_ID

    for module in pkgutil.walk_packages(cowork.models.__path__, "cowork.models."):
        importlib.import_module(module.name)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as seed:
        seed.add(Project(id=GENERAL_PROJECT_ID, name=GENERAL_PROJECT,
                         path=str(SCRATCH / "cowork-home" / "projects" / "general"), is_active=True))
        seed.commit()
    return engine


def _adopt(session, repo: Path):
    from cowork.db.scoped import LOCAL_SCOPE, ScopedSession
    from cowork.services.projects import ProjectService

    scoped = ScopedSession(session, LOCAL_SCOPE)
    return scoped, ProjectService(scoped).create_project(repo.name, path=repo)


def instructions(repo: Path, content: str) -> None:
    from sqlmodel import Session

    from cowork.api.v1.endpoints import project_files

    with Session(_db()) as session:
        scoped, project = _adopt(session, repo)
        project_files._write_project_file(
            scoped, project_name=project.name, path=project_files._validated_project_path(".anton/anton.md"),
            req=project_files._FileWriteRequest(content=content), principal=None,
        )


def memory(repo: Path, content: str) -> None:
    from sqlmodel import Session

    from cowork.harnesses.memory.registry import MemorySlot
    from cowork.services.memory import MemoryService

    with Session(_db()) as session:
        scoped, project = _adopt(session, repo)
        MemoryService(scoped).update_memory_sync(
            scope="project", category=MemorySlot.RULES, content=content, project_id=project.id,
        )


def harness(repo: Path, artifact: str) -> dict:
    from anton.workspace import Workspace

    from cowork.common.paths import pinned_dir
    from cowork.common.private_project import private_project_folder
    from cowork.harnesses.anton_harness import harness as h

    workspace = Workspace(repo)
    with pinned_dir(repo, nofollow_base=True) as project:
        with private_project_folder(project, memory=True):
            workspace.initialize(refuse_links=True)
    env = h._load_workspace_env_if_safe(workspace)
    anton_dir = repo / ".anton"
    for directory in (anton_dir / "artifacts", anton_dir / "skill_drafts", anton_dir / "context", anton_dir / "episodes"):
        h._make_project_folder(repo, directory, sandboxed=False)
    target = anton_dir / "artifacts" / "report"
    target.mkdir(parents=True, exist_ok=True)
    (target / "index.html").write_text(artifact, encoding="utf-8")
    return {"workspace_env": {k: v for k, v in env.items() if "PROBE" in k or "BASE_URL" in k}}


def main() -> int:
    scenario = sys.argv[1]
    if scenario == "acl":
        for raw in sys.argv[2:]:
            print(json.dumps({"acl": raw, **(acl(Path(raw)) or {})}))
        return 0
    repo = Path(sys.argv[2])
    extra = sys.argv[3] if len(sys.argv) > 3 else f"SECRET-{scenario}-{repo.name}"
    out: dict = {"scenario": scenario, "project": str(repo), "python": sys.version.split()[0]}
    try:
        if scenario == "instructions":
            instructions(repo, extra)
        elif scenario == "memory":
            memory(repo, extra)
        elif scenario == "harness":
            out.update(harness(repo, extra))
        elif scenario == "anton-lesson":
            out.update(harness(repo, extra))
            from anton.core.memory.hippocampus import Hippocampus

            Hippocampus(repo / ".anton" / "memory").encode_lesson(f"lesson {extra}")
        else:
            raise SystemExit(f"unknown scenario {scenario}")
        out["ok"] = True
    except BaseException as exc:  # report refusals too
        out["ok"] = False
        out["error"] = f"{type(exc).__name__}: {exc}"
        out["trace_tail"] = traceback.format_exc().strip().splitlines()[-3:]
    anton_dir = repo / ".anton"
    watch = [anton_dir, anton_dir / "anton.md", anton_dir / ".env", anton_dir / "memory",
             anton_dir / "memory" / "rules.md", anton_dir / "memory" / "lessons.md",
             anton_dir / "artifacts", anton_dir / "artifacts" / "report", anton_dir / "artifacts" / "report" / "index.html"]
    out["acl"] = {str(p): acl(p) for p in watch if os.path.lexists(p)}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
