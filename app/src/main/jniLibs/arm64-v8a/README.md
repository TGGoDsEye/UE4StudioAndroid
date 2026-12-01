Ye folder abhi khali he - GitHub Actions workflow build ke time khud yahan
2 files bana ke daal deta he:

  libcrn_dump.so   <- native-src/crn/crn_dump.cpp se (self-contained)
  libacl_dump.so   <- native-src/acl_dump.cpp se (ACL library github se
                      clone karke, jaisa README.md ke "Abhi kya chalega"
                      section me likha he)

Naam me "lib" prefix aur ".so" extension jaan-bujh ke he (chahe ye andar se
plain executable ho) - Android installer isi naam-pattern wali files ko hi
exec-permission ke saath APK se extract karta he.

Local machine par khud test karna ho (CI ke bina), wahi 2 compile command
.github/workflows/android-build.yml me likhe hain - wahi copy-paste kar lena.
