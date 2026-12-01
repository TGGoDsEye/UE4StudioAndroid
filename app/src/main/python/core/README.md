# core - PAK unpack + smart search/unpack

    core/package.py   uasset/uexp reader (Package, R, read_props)
    core/pak/         PAK engine: scan_pak (index padhna), Engine (decrypt+decompress), KeyStore (seeds/salts)
    core/smart/       PakIndex (SQLite index, sync/find/search), Resolver (smart unpack + dependency report)
    core/formats/     UE4 formats ka code: texture, mesh, static, material, props, model (GLB), anim  (pehle root pe ue4*.py; ab root pe sirf alias)
    core/tools.py     native helper binaries (crn_dump, acl_dump) dhundhna
    core/adapters/    Pillow, texture2ddecoder, wem2ogg, crn_dump ka ek darwaza (lazy, runtime pip install nahi)
    core/quality.py   pick_mip(): texture quality (highest/medium/low) -> kaunsa mip
    services/         paths (folders), settings (UI se, schema ke saath), context (app start wiring)

    core/types.py     Result / ApiError / jsonable (common JSON format)     core/base.py   Module contract, @action, param validation, Context
    core/registry.py  modules/ ko khud load karta hai, `module.action` chalata hai, exceptions ko error codes me badalta hai
    modules/          har folder ek feature: app, pak, texture, props, audio, model, anim   (naya = modules/_template copy karo)
    api/              Api (UI ka ek darwaza), jobs (lambe kaam + progress), http.py (local server, token + path safety)
    ui/               nayi UI (plain HTML/CSS/JS + three.js), api.js ke through hi server se baat karti hai
    serve.py          dev server: python serve.py /sdcard/UE4_Viewer   (UI: http://127.0.0.1:8765/)

Rule: core UI ya settings file kabhi import nahi karta. Folder paths, keys file, native lib paths sab argument se aate hain.

## Folders (services/ banayega)
    UE4_Viewer/PAK      user ke .pak files          (input)
    UE4_Viewer/INDEX    pakindex.sqlite3 + keys.json (index aur UI wali keys file)
    UE4_Viewer/CACHE    viewer ke liye unpack hui files (kabhi bhi delete kar sakte ho)
    UE4_Viewer/OUTPUT   user ne jo save/export kiya
    UE4_Viewer/UNPACKED pehle se unpack ki hui files (optional; PAK index me na mile to yahan se - `.../Content/...` layout)

## Use
    from core.pak import KeyStore, Engine
    from core.smart import PakIndex, Resolver

    keys  = KeyStore.load(base + "/INDEX/keys.json")          # default keys + UI wali user file
    index = PakIndex(base + "/INDEX/pakindex.sqlite3")
    index.sync(base + "/PAK")                                  # app start pe: sirf naye/badle PAK padhe jate hain
    rs    = Resolver(index, Engine(keys), base + "/CACHE")

    index.search("emote dance 460")                            # search box (~60-90 ms @ 440k files)
    index.find_package_files("/Game/X/Y")                      # exact lookup (~0.01 ms)
    report = rs.resolve("/Game/X/Y", depth=1)                  # viewer click: asset + dependencies unpack

`report`: `root` (unpack hui files), `deps` (dusre PAK se mili dependencies), `missing` (kisi PAK me nahi mili - viewer
baaki dikha de), `problems` (missing_key + layer id / needs_oodle / error). `ok` = koi unpack error nahi (missing alag hai).

## App start (services/)
    from services.context import build_core
    core = build_core("/sdcard/UE4_Viewer", data_dir=app_private_dir)   # folders + settings + keys + engine + index + resolver
    info = core.startup(progress)     # PAK index sync; info = {sync, paks, stats, warnings, notes, adapters} splash/health ke liye
    core.settings.set("theme", "light")                 # UI settings; galat value par SettingsError (message UI ko dikha sakte ho)
    Settings.schema()                                   # UI controls isi se bante hain (choices/min/max/default)

## Adapters
`adapters.status()` -> har lib ka ok/version/hint. Lib na ho to `MissingDependency(name, hint)` - UI "ye feature available nahi" dikhaye.
Core kabhi pip install nahi chalata. (Termux dev shells me `ue4cfg.ensure_deps` abhi bhi hai - app me nahi aayega.)

## Keys (seeds/salts)
`keys_default.json` lib ke saath. UI `KeyStore` se: `show_all()`, `add_secret()`, `delete_secret()`, `add_layer_key()`,
`delete_layer_key()`, `save_user()`. User file default ke upar merge hoti hai. Layer key na ho to `status=missing_key` aur
`layer` id milti hai - UI "layer N ki key add karo" dikha sakta hai.

## Jo maine assume kiya / test nahi hua
- PAK priority: naam ke numbers (patch number) bade = pehle. Manual: `index.set_priority(name, value)`.
- Key ka naam-rule: file ke naam ka stem EK baar (original tool do baar nikalta tha, dotted naamo pe fail). Purana rule fallback me hai.
- Test nahi hua (sample/lib nahi thi): Oodle (compression 7, libUE4.so), native SM4 (libsm4tencent.so), zstd dictionary PAK,
  crunch (.crn) textures (crn_dump binary chahiye, adapter sirf dhundhta hai - compile nahi karta).
- Android pe texture2ddecoder (C) aur wem2ogg (Rust) ke wheels milenge ya nahi - verify nahi kiya (yahan desktop Linux pe test hua).
- texture quality: medium = 1 level chhota, low = 2 level chhota (mera assumption; `core/quality.py` me ek jagah badalna hai).
- Bade PAK ka index banane ka time naapa nahi (sirf query speed synthetic 440k files pe naapi).
- Naye api me abhi nahi: sprite (PaperSprite), text (locres), clean, audit, mesh/static/mat ke alag actions. Ye purane webviewer.py me hain.
- UI sirf desktop Chromium (headless, software WebGL) me test hui hai; asli Android phone / WebView me nahi. MediaRecorder (video) wahan alag se check karna hoga.
- `UNPACKED` (loose) packages browse/search me nahi dikhte, sirf dependency/direct link se khulte hain.
- HTTP server sirf loopback pe; token har run naya. Android WebView me token page ke saath inject hota hai ({{API_TOKEN}}).
- Manual PAK priority: `pak.set_priority` ki value automatic rank (0..n-1) ki scale pe hai (1000 = sabse pehle).

## API (UI yahin se baat karta hai)
    GET/POST /api/<module>.<action>        params: query string ya POST JSON
    GET      /api/_describe                saare modules/actions/params
    POST     /api/_start/<module.action>   lamba kaam -> {"data": {"job": id}};  GET /api/_job?id=...  -> state/progress/result
Har request me token: header `X-Token` ya `?t=`. Response: `{"ok": true, "data": ..., "warnings": [], "ms": 3.1}`
ya `{"ok": false, "error": {"code", "message", "hint", "detail"}}`.  HTTP status: bad_input 400, forbidden 403,
not_found/unknown_* 404, internal 500, baaki 422.
Binary result (PNG/OGG): data me `file` + `content_type` ho to server seedha bytes bhejta hai (Range support), sirf CACHE/OUTPUT ke andar se.
Error codes: bad_input not_found forbidden unknown_module unknown_action missing_dependency(detail.name)
missing_key(detail.layer) needs_oodle unsupported failed internal busy.
Modules asset ke naam se kaam karte hain (`/Game/...` ya PAK ka path), local file path UI se nahi lete. JSON me dict keys string hoti hain.

Actions: app.{health,startup,settings_*,keys_*,cache_clear}  pak.{paks,sync,search,find,package,resolve,extract,set_priority}
texture.{info,png,export,decoder_status}  props.dump  audio.{info,ogg,export}
model.{info,glb,export}   anim.{skeleton,info,json,glb,for_skeleton}
pak.{classify,types,browse}  (asset-class index, neeche)

## Asset-class index (browse by type)
`pak.classify` har package ka **header (.uasset)** padh ke main class (Texture2D, SkeletalMesh, AnimSequence...), category aur (mesh/anim ke liye)
skeleton ka reference index me daalta hai - .uexp (bada data) nahi padhta. Background job hai: `{"seconds": 60}` ka budget, dobara chalao to aage se;
naya/badla PAK aaye to sirf wahi pending hota hai. Fir:
  `pak.types` (kis class ke kitne), `pak.browse` (cls/category/q/skeleton + paging), `anim.for_skeleton` (is skeleton ki saari animations aur meshes).
Classify hone tak `browse` me wo package nahi dikhte (`unclassified` batata hai kitne baaki). Error wale package `category=Unknown` me `err` ke saath.
Naap (mere test machine pe, pure-Python crypto): 499 packages = 4.7 sec (~100 packages/sec). Bade base-game PAK (lakhon packages) ke liye ye
sirf andaza hai (kuch minute se zyada), asli bade PAK pe naapa nahi. 150k synthetic packages pe: browse 6-330 ms, types ~500 ms.

## Model / anim
`model.glb(asset)`: mesh + materials/textures PAK index se sirf zaroori files unpack karke textured GLB (jo texture kahin na mile uske bina).
`anim.glb(asset=<AnimSequence>, mesh=<SkeletalMesh>)`: animated GLB. Iske liye `acl_dump` binary (ACL decoder helper) chahiye:
  settings `native.acl_dump` ya env ACL_DUMP. Build (Termux/desktop): `git clone --depth 1 --branch v1.2.1 https://github.com/nfrechette/acl.git &&
  g++ -std=c++11 -O2 -I acl/includes acl_dump.cpp -o acl_dump`. Android app me NDK se build karna hoga (abhi nahi hua).
Animation ka **Skeleton asset** PAK index (ya UNPACKED folder) me hona chahiye, warna `not_found` + hint (skeleton aksar base-game PAK me hota hai).
Modules ek dusre ko import nahi karte; shared code `core/formats` me hai. Ye test se enforce hota hai (tests/test_model_anim.py).

## UI (ui/)
`python serve.py /sdcard/UE4_Viewer` chalao -> browser/WebView me `http://127.0.0.1:8765/` kholo. Screens (ui.txt ke hisaab se):
splash (logo, developer, socials, index progress) -> home (socials upar, settings icon, PAK status, search, categories, results) ->
asset viewer (texture / model + animations / skeleton / audio / props / file) -> settings (theme, viewer background, sensitivity, resolution,
fps, texture quality, animation export, native tools, Developer option: seeds/salts add/show/delete, cache, diagnostics) -> PAK import.
Apni details: `ui/config.js` (developer naam, Telegram/GitHub/Instagram links) aur logo `ui/assets/logo.svg` - **ye placeholder hain, check/replace karo**.
Home screen query/category/scroll yaad rakhti hai (asset se wapas aane par). "Seeds" = `secret_list`, "Salts" = `layer_keys` (mera assumption).
Video export: viewer canvas ko `MediaRecorder` se record karta hai (webm), fir `POST /api/_upload/video` se OUTPUT/videos me save.
PAK import: browser se `POST /api/_upload/pak` (streaming, .part me likh ke rename) - badi PAK ke liye Android me native copy behtar hoga.
UI tests: `python tests/test_ui.py` (playwright + chromium chahiye; anim tests ko ACL_DUMP).
