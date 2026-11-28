# three.js, vendored

The panel (`/panel`) draws with three.js. The robot's wifi has no internet,
so the library is here and not on a CDN. Nothing is built or changed: these
are the files of the npm package, byte for byte.

- **Version:** `three` 0.187.0 (r187), MIT, from `npm pack three` on 2026-11-28.
- **Tarball:** `three-0.187.0.tgz`, SHA-256
  `ff540832ded0cfe919764d24a3d88f3e2a05f23303f876423e4f893841e90728`
  (its SHA-1 `face29ee2de9bcc31a1b573a76f224e35e0b2894` is the registry's `dist.shasum`).

| Here | In the package | Bytes |
|---|---|---|
| `three.module.js` | `build/three.module.js` | 658,900 |
| `three.core.js` | `build/three.core.js` (the module imports `./three.core.js`) | 1,474,799 |
| `addons/controls/OrbitControls.js` | `examples/jsm/controls/OrbitControls.js` | 40,918 |
| `addons/renderers/CSS2DRenderer.js` | `examples/jsm/renderers/CSS2DRenderer.js` | 7,990 |
| `LICENSE` | `LICENSE` | 1,081 |

The page finds them through the import map in `static/panel/index.html`:

```json
{"imports": {"three": "/static/vendor/three/three.module.js",
             "three/addons/": "/static/vendor/three/addons/"}}
```

Both addons import only `three`, so the import map is all they need.
`tests/test_panel_skeleton.py` checks that every import in this folder ends
at a file in this folder.

## How to update

```sh
cd "$(mktemp -d)" && npm pack three && shasum -a 256 three-*.tgz && tar -xzf three-*.tgz
V=<repo>/src/medbot/static/vendor/three
cp package/build/three.module.js package/build/three.core.js package/LICENSE $V/
cp package/examples/jsm/controls/OrbitControls.js $V/addons/controls/
cp package/examples/jsm/renderers/CSS2DRenderer.js $V/addons/renderers/
```

Then write the new version, hash and sizes above, run `uv run pytest`, and
look at `/panel?mock=1` in a browser. Another addon: copy it to the same
path under `addons/` and check what it imports. Ask before you add one:
this folder is frozen for the panel's packages (`docs/panel/CONTRACTS.md` §1).
