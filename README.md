# UE4 Viewer - Android scaffold

Ye tumhare `ue4app` (step 7) ka Android project scaffold he. `core/`, `modules/`,
`services/`, `api/`, `ui/` seedhe copy kiye gaye hain (`web/` aur `webviewer.py`
jaan-bujh ke nahi liye - wo legacy he, is app me use nahi honge).

## Abhi kya chalega (GitHub push karte hi)

- Pak parsing, decrypt (SM4/AES/ZUC - `gmalg`/`pycryptodome` se), zstd decompress,
  index/sync, PAK import/upload, settings - **sab kaam karega**, kyunki ye saari
  dependencies Chaquopy me bina extra build ke mil jaati hain.
- WebView me tumhari `ui/` wahi chalegi jo abhi web par dekh rahe ho.
- PAK import tumhare device se "PAK files chuno" button se hoga (file chooser
  Kotlin side se jod diya gaya he).

## Abhi kya NAHI chalega (feature-level graceful degrade - crash nahi hoga)

`core/adapters/__init__.py` ka `MissingDependency` fallback isi liye bana he -
neeche wali cheezein missing rahengi jab tak inke Android build nahi ban jaate:

1. **Texture decode** (`texture2ddecoder`) - PyPI par sirf Windows/Mac/manylinux
   (x86_64) wheel hai, ARM Android ke liye nahi. Chaquopy ke `build-wheel` tool
   se is C++ extension ko khud cross-compile karna padega.
2. **Audio** (`wem2ogg`) - Rust se bana he, sirf Windows/manylinux x86_64 wheel.
   Android (`aarch64-linux-android` Rust target) ke liye cross-compile
   Chaquopy ke pip-based flow se directly support nahi hota - ye sabse mushkil
   wala part he. Pehle iske bina launch karna realistic he.
3. **Anim conversion** (`acl_dump`) aur **crunch texture decode** (`crn_dump`)
   - **ye ab ready hain**, kuch alag se karna nahi he. Tumhari zip me `acl_dump.cpp`
   aur `crn/crn_dump.cpp` + headers mile, maine `native-src/` me daal diye hain.
   GitHub Actions workflow build ke time:
     - `crn_dump` seedha compile kar deta he (self-contained he)
     - `acl_dump` ke liye ACL library (header-only, v1.2.1) ko
       `github.com/nfrechette/acl` se clone karke compile karta he (wahi
       jo Termux me `ue4cfg.py` khud karta tha, bas ek baar yahan likh diya)
   Dono `app/src/main/jniLibs/arm64-v8a/libacl_dump.so` /
   `libcrn_dump.so` ban ke APK me seedha bundle ho jayenge.

## Pehli baar build karne se pehle

1. Root `build.gradle` me Chaquopy/AGP/Kotlin ke version numbers likhe hain -
   ye is prompt ke waqt ke latest-known versions hain. Agar build fail ho to
   sabse pehle **in versions ko chaquo.com/chaquopy ke quickstart se match**
   kar lena - gradle plugin version mismatch sabse common fail-reason hota he.
2. `applicationId`/package `com.abyssrte.ue4viewer` rakha he - chaho to apna
   naam daal lo (`app/build.gradle` + Kotlin folder path dono me).

## Push karne ke baad

GitHub Actions (`.github/workflows/android-build.yml`) khud:
- NDK install karega
- native libs build karega (agar source mila)
- `gradle assembleDebug` chalayega
- APK ko Actions ke "Artifacts" section me upload kar dega (`ue4viewer-debug-apk`)

Wahan se download karke phone par side-load kar sakte ho.

## Agla step (texture2ddecoder ka Android build)

Jab chaho batana - Chaquopy ke `build-wheel` tool se is C-extension ko
cross-compile karne ka exact command bana ke de dunga, phir usi `.whl` ko
`app/build.gradle` ke `pip { install "..." }` me daal dena.
