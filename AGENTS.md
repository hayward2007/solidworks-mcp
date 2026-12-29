# Repository work

- Preserve existing work and native CAD baselines. Native SolidWorks COM runs on Windows.
- Portable design CLI: `python -m solidworks_mcp`; installed entry point: `sw-design`.
- Install: `python -m pip install -e .`; Windows CAD/numerical extras: `-e '.[cad]'`.
- Read `docs/design-studio/README.md` for the workflow and `knowledge/product-design-policy.md`
  before mechanical product design. Default RAG mode is quality; do not impose old
  ten-line specs or suppress visual evidence to save tokens.
- Keep numerical inputs, units, references, conditions and uncertainty explicit.
- Routine modelling follows `knowledge/agent-guide.md`: pre-design in Python, fully defined
  sketches, 0/5 numbers or a stated basis, versions with a reason, tolerances with a reason.
- SolidWorks calls with long argument lists belong in `solidworks_mcp/native.py`, sketch relations in
  `constraints.py`. Everything that touches COM runs in the thread of `runtime.py`; portable
  modules (`sizes`, `tolerances`, `revision/store`, `revision/diff`, `predesign/spec`) import no COM.
- `tests/fake_solidworks.py` stands in for SolidWorks with real geometry and the real constraint rank.
  Extend it with a new API call, using the documented number of arguments. Passing there is not a
  SolidWorks test: say so, and list what still has to run on Windows in `docs/design-studio/VALIDATION.md`.
  `python -m solidworks_mcp.native_check` is that run; add a check there with every new native call.
- Never record human approval on the user's behalf, including `design_revision` releases. This restriction applies to
  product-design review records, not ordinary repository code fixes and tests.
- Use the existing dedicated gear/topology tools where applicable. Do not claim
  Windows CAD, physical tests, FEA or sensor validation from portable unit tests.
- Shared service logic belongs in `solidworks_mcp/design`; both MCP servers and the
  CLI use it. No provider API calls, hidden shell evaluation or automatic uploads.
- Tests: `python -m unittest solidworks_mcp.tests.test_design_studio solidworks_mcp.tests.test_setup solidworks_mcp.tests.test_gears solidworks_mcp.tests.test_topopt solidworks_mcp.tests.test_verification solidworks_mcp.tests.test_runtime solidworks_mcp.tests.test_connect solidworks_mcp.tests.test_revision solidworks_mcp.tests.test_predesign solidworks_mcp.tests.test_drawing solidworks_mcp.tests.test_server solidworks_mcp.tests.test_native_check` (without `cadquery-ocp-novtk` the kernel tests are skipped). Started from the MCP server's `execute_python`, pass `stdin=subprocess.DEVNULL`: an inherited stdio pipe makes the CLI test hang.
- The wheel build copies `knowledge/` into packaged resources. Edit the source corpus,
  not a generated duplicate. Private artifacts/DB/reports belong in `.design-studio/`.
