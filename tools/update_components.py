"""Katalogdaki ortak bileşenleri (yt-dlp, FFmpeg, Deno) resmi yayınlardan güncel tutar.

    GITHUB_TOKEN=... python tools/update_components.py catalog.json
    python tools/update_components.py catalog.json --add ffmpeg     # bileşeni kataloğa ilk kez ekler

Yalnızca `update` alanı olan bileşenlere dokunur. Kurallar:
- Her dosya içeriği değişmeyen bir adresle ve yayıncının yayımladığı SHA-256 ile yazılır
  (FFmpeg için BtbN'nin tarihli `autobuild-…` etiketi; "latest" etiketi her gün yeniden derlenir).
- Yeni sürüm yalnızca seri değişince eklenir (FFmpeg 7.1 → 8.0; yt-dlp ve Deno'da her sürüm yeni
  seridir). Aynı serinin günlük yeniden derlemesi eklenmez.
- En yeni sürümün dosyası artık indirilemiyorsa (eski etiketler silinir) aynı serinin en yeni
  derlemesiyle değiştirilir. Eski sürümlerden indirilemeyen ya da sayıca fazla olanlar silinir;
  bir uygulamanın tam sürümle istediği sürüm hiç silinmez.

Günlük iş akışı (.github/workflows/components.yml) bunu çalıştırır, katalog değiştiyse doğrulayıp
gönderir. CLD Hub ayrıca yt-dlp'yi kendisi de denetler (YouTube düzeltmeleri aynı gün çıkar).
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

API = "https://api.github.com/repos"
KEEP_VERSIONS = 3

META = {
    "yt-dlp": {
        "name": "yt-dlp", "kind": "tool", "homepage": "https://github.com/yt-dlp/yt-dlp",
        "description": {"en": "Downloads video and audio from YouTube and many other sites.",
                        "tr": "YouTube ve birçok siteden video ve ses indirir."},
        "license": {"name": "Unlicense (the executable bundles GPL-3.0 libraries)",
                    "url": "https://github.com/yt-dlp/yt-dlp/blob/master/LICENSE", "commercial": True},
    },
    "ffmpeg-btbn": {
        "id": "ffmpeg", "name": "FFmpeg", "kind": "tool", "homepage": "https://ffmpeg.org",
        "description": {"en": "Converts, cuts and joins audio and video (LGPL build by BtbN).",
                        "tr": "Ses ve videoyu dönüştürür, keser ve birleştirir (BtbN'nin LGPL derlemesi)."},
        # BtbN'nin LGPL çeşidi --enable-version3 ile derlenir: LGPL 2.1 değil 3 (paketteki LICENSE.txt de öyle).
        "license": {"name": "LGPL-3.0-or-later", "url": "https://ffmpeg.org/legal.html", "commercial": True},
    },
    "deno": {
        "name": "Deno", "kind": "runtime", "homepage": "https://deno.com",
        "description": {"en": "JavaScript runtime that yt-dlp uses for YouTube.",
                        "tr": "yt-dlp'nin YouTube için kullandığı JavaScript çalıştırıcısı."},
        "license": {"name": "MIT", "url": "https://github.com/denoland/deno/blob/main/LICENSE.md",
                    "commercial": True},
    },
}
ADD_NAMES = {"yt-dlp": "yt-dlp", "ffmpeg": "ffmpeg-btbn", "deno": "deno"}


class UpstreamError(RuntimeError):
    pass


def sha_from_sums(text: str, asset: str) -> str | None:
    """'HASH  ad' listesinden (yt-dlp, BtbN) bir dosyanın özeti; tek özetli dosyada o özet (Deno)."""
    for line in text.splitlines():
        parts = line.replace("*", " ").split()
        if len(parts) >= 2 and parts[-1] == asset and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    hashes = re.findall(r"\b[0-9a-fA-F]{64}\b", text)
    return hashes[0].lower() if len(hashes) == 1 else None


class Upstream:
    """Bir kaynağın en yeni yayını → katalog sürüm kaydı ({version, series, date, platforms})."""

    def __init__(self, http):
        self.http = http

    def _json(self, url):
        resp = self.http.get(url, timeout=30)
        if resp.status_code == 403 and "rate limit" in resp.text.lower():
            raise UpstreamError("GitHub API rate limit")
        resp.raise_for_status()
        return resp.json()

    def _text(self, url) -> str:
        resp = self.http.get(url, timeout=30)
        resp.raise_for_status()
        return resp.text

    @staticmethod
    def _asset(release: dict, name: str) -> dict:
        for asset in release.get("assets") or []:
            if asset.get("name") == name:
                return asset
        raise UpstreamError(f"{name} yok ({release.get('tag_name')})")

    def _file(self, asset: dict, sums: str, **extra) -> dict:
        sha = sha_from_sums(sums, asset["name"])
        if not sha:
            raise UpstreamError(f"{asset['name']} için özet yok")
        return {"url": asset["browser_download_url"], "sha256": sha, "size": int(asset.get("size") or 0), **extra}

    def ytdlp(self) -> dict:
        release = self._json(f"{API}/yt-dlp/yt-dlp/releases/latest")
        sums = self._text(self._asset(release, "SHA2-256SUMS")["browser_download_url"])
        tag = release["tag_name"]
        return {
            "version": tag, "series": tag, "date": (release.get("published_at") or "")[:10], "channel": "stable",
            "platforms": {
                "windows": [{"tools": {"yt-dlp": "yt-dlp.exe"},
                             "files": [self._file(self._asset(release, "yt-dlp_win.zip"), sums, unpack="zip")]}],
                "linux": [{"tools": {"yt-dlp": "yt-dlp"},
                           "files": [self._file(self._asset(release, "yt-dlp_linux"), sums, path="yt-dlp")]}],
            },
        }

    FFMPEG = {"windows": (r"ffmpeg-n(\d+)\.(\d+)[^/]*-win64-lgpl-\1\.\2\.zip", "zip", ".exe"),
              "linux": (r"ffmpeg-n(\d+)\.(\d+)[^/]*-linux64-lgpl-\1\.\2\.tar\.xz", "tar.xz", "")}

    def ffmpeg(self) -> dict:
        """BtbN'nin en yeni tarihli derlemesi; platform başına en yüksek kararlı seri (n7.1 gibi)."""
        releases = self._json(f"{API}/BtbN/FFmpeg-Builds/releases?per_page=10")
        release = next((r for r in releases if str(r.get("tag_name", "")).startswith("autobuild-")), None)
        if not release:
            raise UpstreamError("BtbN: tarihli derleme yok")
        sums = self._text(self._asset(release, "checksums.sha256")["browser_download_url"])
        platforms, series = {}, ()
        for platform, (pattern, unpack, exe) in self.FFMPEG.items():
            found = [(tuple(map(int, m.groups())), a) for a in release.get("assets") or []
                     if (m := re.fullmatch(pattern, a.get("name", "")))]
            if not found:
                continue
            number, asset = max(found, key=lambda item: item[0])
            series = max(series, number)
            wanted = [f"ffmpeg{exe}", f"ffprobe{exe}", "LICENSE.txt"]
            platforms[platform] = [{"tools": {"ffmpeg": f"ffmpeg{exe}", "ffprobe": f"ffprobe{exe}"},
                                    "files": [self._file(asset, sums, unpack=unpack, only=wanted)]}]
        if not platforms:
            raise UpstreamError("BtbN: LGPL derlemesi bulunamadı")
        series = ".".join(map(str, series))
        stamp = re.search(r"(\d{4})-(\d{2})-(\d{2})", release["tag_name"])
        date = "-".join(stamp.groups()) if stamp else ""
        return {"version": f"{series}-{date.replace('-', '')}" if date else series, "series": series,
                "date": date, "platforms": platforms}

    def deno(self) -> dict:
        release = self._json(f"{API}/denoland/deno/releases/latest")
        version = release["tag_name"].lstrip("v")
        platforms = {}
        for platform, (name, exe) in {"windows": ("deno-x86_64-pc-windows-msvc.zip", "deno.exe"),
                                      "linux": ("deno-x86_64-unknown-linux-gnu.zip", "deno")}.items():
            asset = self._asset(release, name)
            sums = self._text(self._asset(release, name + ".sha256sum")["browser_download_url"])
            platforms[platform] = [{"tools": {"deno": exe}, "files": [self._file(asset, sums, unpack="zip")]}]
        return {"version": version, "series": version, "date": (release.get("published_at") or "")[:10],
                "platforms": platforms}

    def latest(self, source: str) -> dict:
        return {"yt-dlp": self.ytdlp, "ffmpeg-btbn": self.ffmpeg, "deno": self.deno}[source]()

    def reachable(self, url: str) -> bool:
        """Dosya yerinde mi? Yalnızca "yok" yanıtı (404/410) silinmiş sayılır; başka hatada emin değiliz.

        API anahtarı gönderilmez: GitHub'ın dosya sunucusu anahtarlı isteği 401 ile reddeder ve her
        dosya silinmiş görünürdü (katalog her gün boşuna değişiyordu)."""
        try:
            resp = self.http.head(url, allow_redirects=True, timeout=30, headers={"Authorization": None})
        except requests.RequestException:
            return True
        return resp.status_code not in (404, 410)


def _series(version: dict) -> str:
    return version.get("series") or version.get("version") or ""


def _urls(version: dict):
    for builds in (version.get("platforms") or {}).values():
        for build in builds:
            for file in build.get("files") or []:
                yield file.get("url")


def pinned_versions(catalog: dict, component_id: str) -> set[str]:
    """Bir uygulamanın tam sürümle istediği sürümler (bunlar hiç silinmez)."""
    return {r["version"] for app in catalog.get("apps") or [] for r in app.get("requires") or []
            if isinstance(r, dict) and r.get("component") == component_id and r.get("version")}


def update_component(component: dict, latest: dict, upstream: Upstream, pinned: set[str]) -> list[str]:
    """Bileşeni günceller; yapılan değişikliklerin açıklamasını döndürür."""
    changes = []
    versions = list(component.get("versions") or [])
    newest = versions[0] if versions else None
    if newest is None or _series(newest) != _series(latest):
        if not any(v.get("version") == latest["version"] for v in versions):
            versions.insert(0, latest)
            changes.append(f"{component['id']}: yeni sürüm {latest['version']}")
    elif newest.get("version") != latest["version"] and not all(upstream.reachable(u) for u in _urls(newest)):
        if newest.get("version") in pinned:
            versions.insert(0, latest)
        else:
            versions[0] = latest
        changes.append(f"{component['id']}: {newest.get('version')} indirilemiyor, yerine {latest['version']}")

    kept = []
    for index, version in enumerate(versions):
        label = version.get("version")
        if index == 0 or label in pinned:
            kept.append(version)
        elif len(kept) < KEEP_VERSIONS and all(upstream.reachable(u) for u in _urls(version)):
            kept.append(version)
        else:
            changes.append(f"{component['id']}: eski sürüm {label} kaldırıldı")
    for label in pinned - {v.get("version") for v in kept}:
        changes.append(f"UYARI {component['id']}: uygulamanın istediği {label} sürümü katalogda yok")
    component["versions"] = kept
    return changes


def add_component(catalog: dict, name: str, upstream: Upstream) -> list[str]:
    source = ADD_NAMES[name]
    meta = dict(META[source])
    cid = meta.pop("id", source)
    components = catalog.setdefault("components", [])
    if any(c.get("id") == cid for c in components):
        return [f"{cid}: zaten katalogda"]
    components.append({"id": cid, **meta, "update": source, "versions": [upstream.latest(source)]})
    return [f"{cid}: kataloğa eklendi"]


def run(catalog: dict, upstream: Upstream, add: list[str] = ()) -> list[str]:
    changes = []
    for name in add:
        changes += add_component(catalog, name, upstream)
    for component in catalog.get("components") or []:
        source = component.get("update")
        if not source:
            continue
        try:
            latest = upstream.latest(source)
        except (UpstreamError, requests.RequestException, KeyError) as ex:
            changes.append(f"UYARI {component.get('id')}: kaynağa ulaşılamadı: {ex}")
            continue
        changes += update_component(component, latest, upstream, pinned_versions(catalog, component["id"]))
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("catalog")
    parser.add_argument("--add", action="append", choices=sorted(ADD_NAMES), default=[])
    args = parser.parse_args()

    path = Path(args.catalog)
    catalog = json.loads(path.read_text(encoding="utf-8"))
    session = requests.Session()
    session.headers["Accept"] = "application/vnd.github+json"
    session.headers["User-Agent"] = "cld-hub-store"
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        session.headers["Authorization"] = f"Bearer {token}"

    changes = run(catalog, Upstream(session), args.add)
    real = [c for c in changes if not c.startswith("UYARI")]
    for line in changes:
        print(line)
    if real:
        catalog["last_updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        path.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(real)} değişiklik")
    return 0


if __name__ == "__main__":
    sys.exit(main())
