#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
bt=${BUILD_TOOLS:-${ANDROID_HOME:?Set ANDROID_HOME}/build-tools/35.0.0}
platform=${ANDROID_JAR:-${ANDROID_HOME}/platforms/android-35/android.jar}
out=.build
mkdir -p "$out"/{classes,lib,dex,gen/local/mediashelf}
python3 nas.py > "$out/gen/local/mediashelf/Nas.java"  # the NAS, from share.conf
while read -r dep; do
    dest="$out/lib/${dep##*/}"
    if [[ ! -s "$dest" ]]; then
        curl -fsSL "https://repo.maven.apache.org/maven2/$dep" -o "$dest.part"
        mv "$dest.part" "$dest"
    fi
done < dependencies.txt
sha256sum --check --status dependencies.sha256
"$bt/aapt2" compile --dir res -o "$out/res.zip"
"$bt/aapt2" link -I "$platform" --manifest AndroidManifest.xml -o "$out/app.apk" "$out/res.zip"
# TMDB key (v3 API key or v4 read token) from the untracked tmdb.key; empty disables lookups.
key=$([[ -f tmdb.key ]] && tr -d '[:space:]' < tmdb.key || true)
[[ $key =~ ^[A-Za-z0-9._-]*$ ]] || { echo "tmdb.key has unexpected characters" >&2; exit 1; }
printf 'package local.mediashelf;\nfinal class Secrets { static final String TMDB = "%s"; }\n' "$key" > "$out/gen/local/mediashelf/Secrets.java"
rm -rf "$out/classes"; mkdir -p "$out/classes"
javac --release 8 -cp "$platform:$out/lib/*" -d "$out/classes" src/local/mediashelf/*.java "$out"/gen/local/mediashelf/*.java
jar cf "$out/app.jar" -C "$out/classes" .
"$bt/d8" --min-api 28 --lib "$platform" --output "$out/dex" "$out/app.jar" "$out"/lib/*.jar
(cd "$out/dex" && zip -q -0 ../app.apk classes*.dex)
"$bt/zipalign" -f 4 "$out/app.apk" "$out/aligned.apk"
key="$out/development.p12"
if [[ ! -f "$key" ]]; then
    (umask 077; keytool -genkeypair -keystore "$key" -storepass android -keypass android -alias shelf -keyalg RSA -validity 10000 -dname 'CN=Media Shelf Local Development')
fi
"$bt/apksigner" sign --ks "$key" --ks-pass pass:android --out MediaShelf.apk "$out/aligned.apk"
"$bt/apksigner" verify MediaShelf.apk
