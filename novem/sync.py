from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

import requests

from .api_ref import NovemException

# Written at the root of a dump that may not hold every managed file, so a
# later load knows not to delete what the dump merely could not see.
PARTIAL_MARKER = ".novem-partial"

# Files the sync must not manage even if they list DELETE. `notifications`
# is the caller's own per-resource preference, and a DELETE on it resets that
# preference to the default rather than removing a stored file, so restoring
# a dump that lacks it would silently reset the preference.
_UNMANAGED = frozenset({"/notifications"})


class NovemTreeSync:
    """
    Shared `--dump` / `--load` tree-sync logic for the resource APIs.

    A resource exposes its state as a tree of files under an HTTP path. Dump
    walks that tree to disk; load treats a dumped folder as the desired state
    and syncs the remote tree to match it (create / overwrite / delete).

    Concrete classes mix this in and provide one hook plus the usual
    ``self._session`` / ``self.user`` attributes:

      * ``_sync_base(user_aware)`` - the resource's base URL WITHOUT a trailing
        slash (e.g. ``.../vis/plots/myplot``). When ``user_aware`` is true and
        the resource belongs to another user, return that user-scoped path.

    Only real, round-trippable files are synced. The directory listing reports
    every leaf as ``type="file"``, so selection keys on the DELETE verb in each
    node's ``actions``: read-only files (no DELETE) and virtual/computed files
    like ``notifications`` (POST but no DELETE) are excluded. POST alone is no
    sign of a stored file: a mail's ``status`` sends the mail and a job's
    ``data`` runs the job, and both are POST-only. Shares
    (``/shared/``) round-trip as links created via PUT; tags (``/tags/``) and
    ``notifications`` are excluded entirely.

    A dump of another user's resource only holds what that user's shares
    let the caller see, so it can omit files the owner has (a read-only
    sharee does not see ``config`` or ``data`` at all). Such a dump is marked
    partial (see ``PARTIAL_MARKER``) and loading it never deletes. If
    listings come to report each caller's own actions, a sharee without
    DELETE will dump and load little or nothing: selection deliberately does
    not fall back to POST (see above).
    """

    # supplied by the concrete NovemAPI subclass
    _session: requests.Session
    user: Optional[str]
    whoami: Callable[[], str]  # declared only: a method here would shadow NovemAPI's

    def _identity(self) -> Optional[str]:
        """Our username, or None when the lookup fails.

        A dump only needs this to tell whether it is complete. When we cannot
        tell, the caller treats the dump as partial: a load then never
        deletes, which is the safe side.
        """
        try:
            return self.whoami()
        except (NovemException, requests.RequestException):
            return None

    def _sync_base(self, user_aware: bool) -> str:  # pragma: no cover - hook
        raise NotImplementedError

    # Directories a walk lists but does not descend into, mapped to a short
    # reason. Set by a resource whose children under that path are generated
    # per-entry rather than stored, so descending costs a full subtree per
    # entry and grows without bound as entries accumulate (see NovemRepoAPI).
    _walk_no_recurse: Dict[str, str] = {}

    @staticmethod
    def _norm_walk_path(path: str) -> str:
        """Collapse a walk path to a canonical ``/a/b`` (the root is ``""``).

        Walk paths are built by concatenation and arrive with doubled or
        trailing slashes (``//commits``), so compare on this form.
        """
        parts = [p for p in path.split("/") if p]
        return f"/{'/'.join(parts)}" if parts else ""

    def _walk_skip(self, root: str, child: str) -> Optional[str]:
        """Why a walk from ``root`` must not descend into ``child``, or None.

        A walk rooted *inside* a marker - ``/commits/<sha>`` rather than ``/``
        or ``/commits`` - is a deliberate browse of one entry and expands as
        normal. So the contents stay reachable; they just stop being something
        an unqualified walk drags in.
        """
        root = self._norm_walk_path(root)
        child = self._norm_walk_path(child)

        for marker, reason in self._walk_no_recurse.items():
            rooted_inside = root == marker or root.startswith(f"{marker}/")
            if rooted_inside and root[len(marker) :].strip("/"):
                continue
            if child == marker or child.startswith(f"{marker}/"):
                return reason
        return None

    def api_dump(self, outpath: str) -> None:
        """
        Walk the remote tree and write every round-trippable file to disk.
        """
        read_root = f"{self._sync_base(user_aware=True)}/"
        out = Path(outpath)
        marker = out / PARTIAL_MARKER

        # Our own resource dumps in full. Another user's resource shows only
        # what our share grants, so files its owner has may be missing.
        partial = bool(self.user) and self.user != self._identity()
        if partial:
            out.mkdir(parents=True, exist_ok=True)
            marker.write_text(
                "This dump was taken through another user's share and may omit files.\n"
                "Loading it creates and overwrites files but never deletes any.\n",
                encoding="utf-8",
            )
            print(f"Partial dump:    {marker}")
        elif marker.exists():
            marker.unlink()

        def write_file(api_path: str, content: str) -> None:
            fp = out / api_path.lstrip("/")
            if not fp.parent.exists():
                fp.parent.mkdir(parents=True, exist_ok=True)
                print(f"Creating folder: {fp.parent}")
            fp.write_text(content, encoding="utf-8")
            print(f"Writing file:    {fp}")

        def rec_tree(path: str) -> None:
            req = self._session.get(f"{read_root}{path}")
            if not req.ok:
                return

            headers = req.headers
            tp = headers.get("X-NVM-Type", headers.get("X-NS-Type", "file"))

            if tp == "file":
                # skip files with default values
                if headers.get("x-nvm-default", "").lower() == "true":
                    print(f"Skipping default: {out / path.lstrip('/')}")
                    return
                write_file(path, req.text)
                return

            nodes: List[Dict[str, str]] = req.json()
            for r in nodes:
                if r["type"] in ["system_file", "system_dir"]:
                    continue
                child_path = f"{path}/{r['name']}"

                # tags are managed via the -t CLI flag, not the load/dump sync
                if child_path == "/tags" or child_path.startswith("/tags/"):
                    continue

                # /shared/ markers are links dumped as empty files
                if r["type"] in ["file", "link"] and child_path.startswith("/shared/"):
                    write_file(child_path, "")
                    continue

                # Only round-trip real file_content-backed files (those with a
                # DELETE verb); skip read-only and virtual/computed files.
                if r["type"] in ["file", "link"] and "DELETE" not in r.get("actions", []):
                    continue

                if child_path in _UNMANAGED:
                    continue

                skip = self._walk_skip("", child_path)
                if skip:
                    print(f"Skipping {skip}: {child_path}")
                    continue

                rec_tree(child_path)

        rec_tree("")

    def _collect_local_files(self, inpath: str) -> Dict[str, str]:
        """
        Walk a dumped folder and return {api_path: content} for every file,
        keyed by the api path it maps to (e.g. "/config/type").
        """
        files: Dict[str, str] = {}

        def walk(full: Path, api_path: str) -> None:
            # tags are managed via the -t CLI flag, not the load/dump sync
            if api_path == "/tags" or api_path.startswith("/tags/"):
                return

            if api_path == f"/{PARTIAL_MARKER}":
                return

            if full.is_file():
                files[api_path] = full.read_text(encoding="utf-8")
            elif full.is_dir():
                for name in sorted(p.name for p in full.iterdir()):
                    walk(full / name, f"{api_path}/{name}")

        walk(Path(inpath), "")
        return files

    def _collect_remote_files(self, read_root: str) -> Tuple[Dict[str, str], Set[str]]:
        """
        Walk the current remote tree and return (files, skipped):
          * files   - {api_path: content} for every real, round-trippable file
          * skipped - api paths that exist remotely but the sync does not manage
                      (virtual/computed or read-only files, e.g. `notifications`)

        `skipped` lets api_load ignore local copies of those paths rather than
        trying to (re)create them on every run. Mirrors api_dump's filtering.
        """
        files: Dict[str, str] = {}
        skipped: Set[str] = set()

        def rec_tree(path: str) -> None:
            req = self._session.get(f"{read_root}{path}")
            if not req.ok:
                return

            headers = req.headers
            tp = headers.get("X-NVM-Type", headers.get("X-NS-Type", "file"))

            if tp == "file":
                # skip files with default values
                if headers.get("x-nvm-default", "").lower() == "true":
                    return
                files[path] = req.text
                return

            nodes: List[Dict[str, str]] = req.json()
            for r in nodes:
                if r["type"] in ["system_file", "system_dir"]:
                    continue
                child_path = f"{path}/{r['name']}"

                # tags are managed via the -t CLI flag, not the sync
                if child_path == "/tags" or child_path.startswith("/tags/"):
                    continue

                # /shared/ markers are links round-tripped as empty files
                if r["type"] in ["file", "link"] and child_path.startswith("/shared/"):
                    files[child_path] = ""
                    continue

                # Only round-trip real file_content-backed files. Read-only
                # files expose no DELETE verb, and virtual/computed files like
                # `notifications` accept POST but no DELETE. Record them as
                # skipped so api_load ignores any stale local copy.
                if r["type"] in ["file", "link"] and "DELETE" not in r.get("actions", []):
                    skipped.add(child_path)
                    continue
                if child_path in _UNMANAGED:
                    skipped.add(child_path)
                    continue
                rec_tree(child_path)

        rec_tree("")
        return files, skipped

    def api_load(self, inpath: str, dry_run: bool = False) -> None:
        """
        Sync a dumped folder into the API, treating the local folder as the
        desired state of the resource:

          * files that don't exist remotely are created
          * files whose content differs are overwritten
          * remote files no longer present locally are deleted, unless the
            dump is partial (see ``PARTIAL_MARKER``)
          * unchanged files are left untouched

        For another user's resource the server's share permissions decide each
        write; a refused write (the server answers 404 or 403, depending on
        the resource) is reported as a failure.

        With dry_run=True no state-changing requests are sent; the actions that
        would be taken are printed instead.
        """
        base = self._sync_base(user_aware=True)
        read_root = f"{base}/"
        prefix = "[dry-run] " if dry_run else ""

        partial = (Path(inpath) / PARTIAL_MARKER).is_file()
        local = self._collect_local_files(inpath)
        remote, skipped = self._collect_remote_files(read_root)

        # don't (re)create local copies of paths the sync doesn't manage
        # (virtual/read-only files like `notifications`)
        to_create = sorted(p for p in local if p not in remote and p not in skipped)
        to_overwrite = sorted(p for p in local if p in remote and local[p] != remote[p])
        # delete deepest paths first so we don't strand children
        to_delete = sorted((p for p in remote if p not in local), reverse=True)
        unchanged = sum(1 for p in local if p in remote and local[p] == remote[p])

        if partial and to_delete:
            # the dump could not see everything, so absence proves nothing
            print(f"{prefix}Partial dump: keeping {len(to_delete)} remote file(s) it does not contain")
            to_delete = []

        created = overwritten = deleted = failed = 0

        for api_path in to_create:
            content = local[api_path]
            if dry_run:
                print(f"{prefix}create:    {api_path} ({len(content)} bytes)")
                created += 1
                continue
            full_api = f"{base}{api_path}"
            if api_path.startswith("/shared/"):
                # shares are links created via PUT with no body
                r = self._session.put(full_api)
            else:
                # PUT is best-effort (file leaves have no PUT route); the POST
                # is what actually creates and writes, so gate success on it.
                self._session.put(full_api)
                r = self._session.post(
                    full_api,
                    headers={"Content-type": "text/plain"},
                    data=content.encode("utf-8"),
                )
            if r.ok:
                print(f"create:    {api_path} ({len(content)} bytes)")
                created += 1
            else:
                print(f"FAILED create:    {api_path} (HTTP {r.status_code})")
                failed += 1

        for api_path in to_overwrite:
            content = local[api_path]
            old = remote[api_path]
            # for single-line values show the actual change, not just a size
            if "\n" not in content.strip() and "\n" not in old.strip():
                detail = f'"{old.strip()}" -> "{content.strip()}"'
            else:
                detail = f"{len(content)} bytes"
            if dry_run:
                print(f"{prefix}overwrite: {api_path} ({detail})")
                overwritten += 1
                continue
            full_api = f"{base}{api_path}"
            r = self._session.post(
                full_api,
                headers={"Content-type": "text/plain"},
                data=content.encode("utf-8"),
            )
            if r.ok:
                print(f"overwrite: {api_path} ({detail})")
                overwritten += 1
            else:
                print(f"FAILED overwrite: {api_path} (HTTP {r.status_code})")
                failed += 1

        for api_path in to_delete:
            if dry_run:
                print(f"{prefix}delete:    {api_path}")
                deleted += 1
                continue
            r = self._session.delete(f"{base}{api_path}")
            if r.ok:
                print(f"delete:    {api_path}")
                deleted += 1
            else:
                print(f"FAILED delete:    {api_path} (HTTP {r.status_code})")
                failed += 1

        summary = f"{prefix}{created} created, {overwritten} overwritten, {deleted} deleted, {unchanged} unchanged"
        if failed:
            summary += f", {failed} failed"
        print(summary)
