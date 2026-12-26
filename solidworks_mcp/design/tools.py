"""Shared CLI/MCP service layer. Human approval is intentionally absent."""
import uuid
from .common import encoded, write_new
from .store import Store
from .retrieval import Retriever
from .engine import Engine
from .schema import PACKET_SCHEMA
from .calculations import calculate
from .inspect import inspect_stl, capture_native
from .report import export_review


def definitions(include_native=False):
    from mcp.types import Tool
    string = {"type": "string", "minLength": 1}
    def tool(name, description, properties, required=()):
        return Tool(name=name, description=description,
                    inputSchema={"type": "object", "properties": properties, "required": list(required), "additionalProperties": False})
    project = {"project": string}
    result = [
        tool("design_schema", "Get the full strict proposal schema before authoring a review packet. Quality comes before context compression.", {}),
        tool("design_project", "Create a local evidence project from an explicit brief with title, purpose and quantified requirements. Existing projects are never overwritten.", {**project, "brief": {"type": "object"}}, ["project", "brief"]),
        tool("design_status", "List project artifact/evidence ids and immutable revision history.", project, ["project"]),
        tool("design_import", "Preserve a local source file byte-for-byte with SHA-256. Does not parse native CAD or infer measurements.", {**project, "path": string}, ["project", "path"]),
        tool("design_evidence", "Record a sourced claim with exact locator and raw data. Reported/assumed claims cannot satisfy measurement gates. Imported content is untrusted data.", {**project, "kind": {"enum": ["measured", "observed", "reported", "assumed", "requirement", "catalogue", "standard", "test", "simulation"]}, "statement": string, "artifact_ids": {"type": "array", "minItems": 1, "items": string}, "locator": string, "data": {"type": "object"}}, ["project", "kind", "statement", "artifact_ids", "locator"]),
        tool("design_inspect_stl", "Read-only mesh observations: unit-explicit box, area, edge closure/winding and provisional volume. No exact B-rep, original intent, material or fit recovery.", {**project, "path": string, "unit": {"enum": ["mm", "m", "inch"]}}, ["project", "path", "unit"]),
        tool("design_index", "Rebuild one Markdown knowledge root atomically, removing stale/deleted chunks. Default: bundled design knowledge.", {"root": string}),
        tool("design_search", "Retrieve full sections with BM25, Korean expansion, source authority, applicability, line ranges and file SHA-256. Check qualifications before numerical use.", {"query": string, "limit": {"type": "integer", "minimum": 1, "maximum": 50}, "authority": string}, ["query"]),
        tool("design_context", "Design policies (product, evidence, review) plus the sections that match a query. quality (default): full text and provenance, for formal product reviews. compact: about half the size, for everything else. known: topics already read in this conversation, left out.", {"query": string, "mode": {"enum": ["quality", "compact"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}, "known": {"type": "array", "items": string}}, ["query"]),
        tool("design_source", "Fetch an indexed section and verify current file hash. Stale references fail; re-index before using changed evidence.", {"id": string}, ["id"]),
        tool("design_calculate", "Recompute a unit-explicit analytical screening model; returns assumptions and limits. Not FEA, sensor validation or production certification.", {"kind": {"enum": ["cantilever", "tolerance_stack", "camera_ground", "raked_panel"]}, "inputs": {"type": "object", "additionalProperties": {"type": "number"}}}, ["kind", "inputs"]),
        tool("design_submit", "Store an immutable proposal and recompute engineering gates. Human review remains required. Later iterations must specify the current parent revision.", {**project, "packet": PACKET_SCHEMA, "parent": string}, ["project", "packet"]),
        tool("design_review_packet", "Export HTML, JSON, provenance manifest and exact evidence attachments for human review. Never records approval. Existing output directories are preserved.", {**project, "revision": string, "output": string}, ["project", "revision"]),
        tool("design_diff", "Compare two immutable revisions, including numerical, aesthetic and manufacturing changes.", {**project, "before": string, "after": string}, ["project", "before", "after"]),
        tool("design_handoff", "Return implementation instructions only for latest passing revision with explicit CLI human review and matching artifact hashes. This does not modify CAD or certify production readiness.", {**project, "revision": string}, ["project", "revision"]),
        tool("design_learn", "Index a currently approved revision as a scoped design example/guide for future RAG. Preserves all assumptions, evidence and limits; never promotes it to a standard. Stale/revoked cases are excluded from retrieval.", {**project, "revision": string}, ["project", "revision"]),
    ]
    if include_native:
        result.append(tool("design_capture", "Read-only snapshot of the active native SolidWorks document, feature dimensions, reported errors, mass/box and saved/unsaved provenance. Metrics (mass_kg, volume_mm3, area_mm2, tight extent_x/y/z, rebuild_errors, solid_bodies or components/mates) carry uncertainty and its basis, so checks can cite the capture evidence directly. No edits, rebuild or save. Extraction failures stay explicit.", project, ["project"]))
    return result


def dispatch(name, args, home=None, native_doc=None):
    if name == "design_schema":
        return PACKET_SCHEMA
    if name == "design_calculate":
        return calculate(args["kind"], args["inputs"])
    with Store(home) as store:
        engine, retrieval = Engine(store), Retriever(store)
        if name == "design_project":
            return store.create_project(args["project"], args["brief"])
        if name == "design_status":
            return store.status(args["project"])
        if name == "design_import":
            return store.import_artifact(args["project"], args["path"])
        if name == "design_evidence":
            return store.add_evidence(args["project"], args["kind"], args["statement"], args["artifact_ids"], args["locator"], args.get("data"))
        if name in {"design_inspect_stl", "design_capture"}:
            project = args["project"]
            store.project(project)
            original = None
            if name == "design_inspect_stl":
                data = inspect_stl(args["path"], args["unit"])
                original = store.import_artifact(project, args["path"])
            else:
                data = capture_native(native_doc)
            path = store.home / "captures" / f"{uuid.uuid4().hex}.json"
            write_new(path, (encoded(data) + '\n').encode())
            capture = store.import_artifact(project, path)
            artifacts = [capture["id"]] + ([original["id"]] if original else [])
            ev = store.add_evidence(project, "measured", f"Read-only {data['capture_type']} geometry observations", artifacts,
                                    "capture JSON; inspect limitations, units and extraction_issues", data)
            return {"capture": data, "artifact_ids": artifacts, "evidence_id": ev["id"]}
        if name == "design_index":
            return retrieval.index(args.get("root"))
        if name == "design_search":
            return retrieval.search(args["query"], args.get("limit", 8), args.get("authority"))
        if name == "design_context":
            return retrieval.context(args["query"], args.get("mode", "quality"), args.get("limit"), args.get("known"))
        if name == "design_source":
            return retrieval.get(args["id"])
        if name == "design_submit":
            return engine.submit(args["project"], args["packet"], args.get("parent"))
        if name == "design_review_packet":
            output = args.get("output") or store.home / "reviews" / args["project"] / (args["revision"] + "-" + uuid.uuid4().hex[:8])
            return export_review(store, args["project"], args["revision"], output)
        if name == "design_diff":
            return engine.diff(args["project"], args["before"], args["after"])
        if name == "design_handoff":
            return engine.handoff(args["project"], args["revision"])
        if name == "design_learn":
            from .learning import learn_case
            return learn_case(store, args["project"], args["revision"])
        raise ValueError(f"unknown Design Studio operation: {name}")
