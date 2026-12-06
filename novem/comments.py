"""Thread context, comment interaction, and in-process MCP server for the novem platform.

The :func:`MCP` factory creates an embeddable MCP server that gives any
MCP-aware agent (Claude, LangChain, custom loops, …) the ability to read
and reply to novem comment threads.  It is *not* a standalone CLI server —
see the ``examples/`` directory for typical integration patterns.
"""

import asyncio
import importlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .api_ref import Novem409, NovemAPI, NovemException, raise_on_response

# Single-letter FQNP type codes to API path plurals
_TYPE_MAP: Dict[str, str] = {
    "p": "plots",
    "g": "grids",
    "m": "mails",
    "d": "docs",
    "j": "jobs",
    "r": "repos",
}


def _split_comment_path(fqnp: str) -> Tuple[str, List[str]]:
    """Split a FQNP into (base, comment_segments).

    Examples:
        "/u/user1/p/my-plot/c/@user2~topic/c/@user3~reply"
        -> ("/u/user1/p/my-plot", ["@user2~topic", "@user3~reply"])

        "/u/user1/p/my-plot" -> ("/u/user1/p/my-plot", [])
    """
    parts = fqnp.strip("/").split("/")
    base_parts: List[str] = []
    comment_segs: List[str] = []
    i = 0
    while i < len(parts):
        if parts[i] == "c" and i + 1 < len(parts):
            comment_segs.append(parts[i + 1])
            i += 2
        else:
            base_parts.append(parts[i])
            i += 1
    return "/" + "/".join(base_parts), comment_segs


@dataclass
class ParsedFQNP:
    """Parsed components of a Fully Qualified Name Path."""

    user: Optional[str] = None
    org: Optional[str] = None
    vis_type: Optional[str] = None
    vis_id: Optional[str] = None
    group_name: Optional[str] = None
    group_type: Optional[str] = None  # "org_group" or "user_group"

    @property
    def is_vis(self) -> bool:
        return self.vis_type is not None

    @property
    def is_group(self) -> bool:
        return self.group_name is not None

    @property
    def owner(self) -> str:
        """The owner/namespace identifier (user or org)."""
        return self.user or self.org or ""


def _parse_fqnp(fqnp: str) -> ParsedFQNP:
    """Parse a FQNP into its components.

    Strips /c/ segments before parsing.

    Examples:
        "/u/user1/p/my-plot"              -> ParsedFQNP(user="user1", vis_type="plots", vis_id="my-plot")
        "/u/user1/grp/my-group"           -> ParsedFQNP(user="user1", group_name="my-group", group_type="user_group")
        "/o/my-org/g/my-group"            -> ParsedFQNP(org="my-org", group_name="my-group", group_type="org_group")
        "/u/user1/p/my-plot/c/@user2~topic" -> ParsedFQNP(user="user1", vis_type="plots", vis_id="my-plot")
        "/u/user1"                        -> ParsedFQNP(user="user1")
        "/o/my-org"                       -> ParsedFQNP(org="my-org")
    """
    base, _ = _split_comment_path(fqnp)
    parts = [p for p in base.strip("/").split("/") if p]

    if len(parts) < 2:
        raise ValueError(f"Invalid FQNP: {fqnp}")

    if parts[0] == "u":
        user = parts[1]
        if len(parts) >= 4:
            if parts[2] == "grp":
                return ParsedFQNP(user=user, group_name=parts[3], group_type="user_group")
            if parts[2] in _TYPE_MAP:
                return ParsedFQNP(user=user, vis_type=_TYPE_MAP[parts[2]], vis_id=parts[3])
        return ParsedFQNP(user=user)

    if parts[0] == "o":
        org = parts[1]
        if len(parts) >= 4 and parts[2] == "g":
            return ParsedFQNP(org=org, group_name=parts[3], group_type="org_group")
        return ParsedFQNP(org=org)

    raise ValueError(f"Invalid FQNP prefix: {parts[0]}")


def _gen_slug() -> str:
    """Generate a slug from the current timestamp."""
    return f"r{int(time.time() * 1000) % 10**10}"


# ---------------------------------------------------------------------------
# Tree data structures — mirror the GQL response
# ---------------------------------------------------------------------------


@dataclass
class Comment:
    """A comment in a thread tree."""

    slug: str
    message: str
    creator: str
    depth: int
    replies: List["Comment"] = field(default_factory=list)
    comment_id: Optional[int] = None
    deleted: bool = False
    edited: bool = False
    num_replies: int = 0
    likes: int = 0
    dislikes: int = 0
    my_reaction: Optional[str] = None
    created: str = ""
    updated: str = ""

    @property
    def ref(self) -> str:
        """REST-style reference: @creator~slug."""
        return f"@{self.creator}~{self.slug}"


@dataclass
class Topic:
    """A topic (thread root) on a visualization."""

    slug: str
    message: str
    creator: str
    comments: List[Comment] = field(default_factory=list)
    topic_id: Optional[int] = None
    audience: str = "public"
    status: str = "active"
    num_comments: int = 0
    likes: int = 0
    dislikes: int = 0
    my_reaction: Optional[str] = None
    edited: bool = False
    created: str = ""
    updated: str = ""

    @property
    def ref(self) -> str:
        """REST-style reference: @creator~slug."""
        return f"@{self.creator}~{self.slug}"


def _dict_to_comment(d: Dict[str, Any]) -> Comment:
    """Convert a GQL comment dict to a Comment."""
    from ._topics import _resolve_mentions

    message = _resolve_mentions(d.get("message", "") or "", d.get("mentions"))
    return Comment(
        slug=d.get("slug", ""),
        message=message,
        creator=d.get("creator", {}).get("username", ""),
        depth=d.get("depth", 0),
        replies=[_dict_to_comment(r) for r in (d.get("replies") or [])],
        comment_id=d.get("comment_id"),
        deleted=d.get("deleted", False),
        edited=d.get("edited", False),
        num_replies=d.get("num_replies", 0),
        likes=d.get("likes", 0),
        dislikes=d.get("dislikes", 0),
        my_reaction=d.get("my_reaction"),
        created=d.get("created", ""),
        updated=d.get("updated", ""),
    )


def _dict_to_topic(d: Dict[str, Any]) -> Topic:
    """Convert a GQL topic dict to a Topic."""
    from ._topics import _resolve_mentions

    message = _resolve_mentions(d.get("message", "") or "", d.get("mentions"))
    return Topic(
        slug=d.get("slug", ""),
        message=message,
        creator=d.get("creator", {}).get("username", ""),
        comments=[_dict_to_comment(c) for c in (d.get("comments") or [])],
        topic_id=d.get("topic_id"),
        audience=d.get("audience", "public"),
        status=d.get("status", "active"),
        num_comments=d.get("num_comments", 0),
        likes=d.get("likes", 0),
        dislikes=d.get("dislikes", 0),
        my_reaction=d.get("my_reaction"),
        edited=d.get("edited", False),
        created=d.get("created", ""),
        updated=d.get("updated", ""),
    )


# ---------------------------------------------------------------------------
# JSON serialization
# ---------------------------------------------------------------------------


def _comment_to_dict(
    c: Comment,
    parent_fqnp: str,
    current_ref: Optional[str] = None,
) -> Dict[str, Any]:
    """Convert a Comment to a JSON-friendly dict."""
    fqnp = f"{parent_fqnp}/c/{c.ref}"
    d: Dict[str, Any] = {
        "ref": c.ref,
        "fqnp": fqnp,
        "author": c.creator,
        "message": c.message,
        "created": c.created,
        "updated": c.updated,
        "edited": c.edited,
        "children": [_comment_to_dict(r, fqnp, current_ref) for r in c.replies],
    }
    if c.ref == current_ref:
        d["current"] = True
    return d


def _topic_to_dict(
    t: Topic,
    base_fqnp: str,
    current_topic_ref: Optional[str] = None,
    current_comment_ref: Optional[str] = None,
) -> Dict[str, Any]:
    """Convert a Topic to a JSON-friendly dict."""
    fqnp = f"{base_fqnp}/c/{t.ref}"
    d: Dict[str, Any] = {
        "ref": t.ref,
        "fqnp": fqnp,
        "author": t.creator,
        "message": t.message,
        "audience": t.audience,
        "created": t.created,
        "updated": t.updated,
        "edited": t.edited,
        "num_comments": t.num_comments,
        "children": [_comment_to_dict(c, fqnp, current_comment_ref) for c in t.comments],
    }
    # Only mark topic as current when it's the deepest focus (no child comment focused)
    if t.ref == current_topic_ref and not current_comment_ref:
        d["current"] = True
    return d


# ---------------------------------------------------------------------------
# Backward compat
# ---------------------------------------------------------------------------


class Message:
    """A comment or reply to post (kept for backward compatibility)."""

    def __init__(self, text: str) -> None:
        self.text = text


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------


class Context(NovemAPI):
    """Thread context for a FQNP.

    Loads the full topic/comment tree from GraphQL and provides navigation
    via /c/ segments in the FQNP.

    Usage::

        # Load full VDE context, focused on a specific comment
        ctx = Context("/u/user1/p/my-plot/c/@user2~topic/c/@user3~reply")
        ctx.topics           # all topics on the VDE
        ctx.topic            # the focused Topic (@user2~topic)
        ctx.comment          # the focused Comment (@user3~reply)

        ctx.reply("Thanks!")                     # reply under @user3~reply
        ctx.reply("Great!", title="agreed")      # slug = @me~agreed

        # Async variants
        await ctx.aload()
        print(await ctx.atxt())
        await ctx.areply("Thanks!")
    """

    def __init__(self, fqnp: str, **kwargs: Any) -> None:
        self._fqnp = fqnp
        self._parsed = _parse_fqnp(fqnp)
        self._base_fqnp, self._comment_chain = _split_comment_path(fqnp)
        super().__init__(**kwargs)
        self._raw_topics: Optional[List[Dict[str, Any]]] = None
        self._raw_vars: Optional[List[Dict[str, Any]]] = None
        self._topics: Optional[List[Topic]] = None
        self._me: str = ""

    # Convenience accessors for backward compat
    @property
    def _user(self) -> str:
        return self._parsed.user or self._parsed.org or ""

    @property
    def _vis_type(self) -> Optional[str]:
        return self._parsed.vis_type

    @property
    def _vis_id(self) -> Optional[str]:
        return self._parsed.vis_id

    @property
    def me(self) -> str:
        """Current authenticated username, fetched from the server via GQL."""
        if not self._me:
            self._load()
        return self._me

    @property
    def _threads_base(self) -> str:
        """REST API base path for threads on this resource."""
        p = self._parsed
        # Prefer the token-resolved identity if the tree is already loaded;
        # otherwise fall back to the config username rather than forcing a
        # network round-trip just to build a path. (_me is populated by the
        # topics fetch and reflects the real, post-rename name.)
        me = self._me or self._config.username or ""

        # Org group: orgs/{org}/groups/{group}/threads
        if p.group_type == "org_group":
            return f"orgs/{p.org}/groups/{p.group_name}/threads"

        # User group: groups/{group}/threads or users/{user}/groups/{group}/threads
        if p.group_type == "user_group":
            prefix = f"users/{p.user}/" if p.user and p.user != me else ""
            return f"{prefix}groups/{p.group_name}/threads"

        # VDE: vis/{type}/{id}/threads or users/{user}/vis/{type}/{id}/threads
        if not p.vis_type or not p.vis_id:
            raise RuntimeError(f"FQNP {self._fqnp} does not reference a visualization or group")
        prefix = f"users/{p.user}/" if p.user and p.user != me else ""
        return f"{prefix}vis/{p.vis_type}/{p.vis_id}/threads"

    # -- Tree access --

    def _load(self) -> None:
        """Lazy-load the topic tree from GQL."""
        if self._raw_topics is not None:
            return
        self._raw_topics, self._raw_vars = self._fetch_raw_topics()
        self._topics = [_dict_to_topic(t) for t in self._raw_topics]

    def reload(self) -> None:
        """Force re-fetch the topic tree from GQL."""
        self._raw_topics = None
        self._raw_vars = None
        self._topics = None
        self._load()

    @property
    def topics(self) -> List[Topic]:
        """All topics on this visualization."""
        self._load()
        assert self._topics is not None
        return self._topics

    @property
    def topic(self) -> Optional[Topic]:
        """The focused topic (first /c/ segment), or None."""
        if not self._comment_chain:
            return None
        ref = self._comment_chain[0]
        for t in self.topics:
            if t.ref == ref:
                return t
        return None

    @property
    def comment(self) -> Optional[Comment]:
        """The deepest focused comment (from /c/ chain), or None."""
        if len(self._comment_chain) < 2:
            return None
        t = self.topic
        if not t:
            return None
        node: Optional[Comment] = None
        comments = t.comments
        for ref in self._comment_chain[1:]:
            for c in comments:
                if c.ref == ref:
                    node = c
                    comments = c.replies
                    break
            else:
                return node
        return node

    def _my_replies(self) -> List[Comment]:
        """Return direct replies from the current user on the focused node."""
        username = self.me
        if not username:
            return []
        node = self.comment or self.topic
        if node is None:
            return []
        children = node.replies if isinstance(node, Comment) else node.comments
        return [r for r in children if r.creator == username]

    @property
    def has_my_reply(self) -> bool:
        """True if the focused comment/topic already has a direct reply from the current user."""
        return len(self._my_replies()) > 0

    def _my_replies_summary(self) -> str:
        """One-line-per-reply summary of existing replies from the current user."""
        replies = self._my_replies()
        if not replies:
            return "(none)"
        lines = []
        for r in replies:
            preview = r.message[:120].replace("\n", " ")
            lines.append(f"- @{r.creator}~{r.slug}: {preview}")
        return "\n".join(lines)

    def to_json(self) -> List[Dict[str, Any]]:
        """Return all topics as a JSON-serializable list of dicts.

        Each topic/comment includes its ``fqnp`` and the deepest node
        in the /c/ chain gets a ``"current": true`` key.
        """
        self._load()
        assert self._topics is not None

        # Determine which refs mark the current focus
        current_topic_ref: Optional[str] = None
        current_comment_ref: Optional[str] = None
        if self._comment_chain:
            current_topic_ref = self._comment_chain[0]
            if len(self._comment_chain) >= 2:
                current_comment_ref = self._comment_chain[-1]

        return [_topic_to_dict(t, self._base_fqnp, current_topic_ref, current_comment_ref) for t in self._topics]

    @property
    def focused_thread(self) -> str:
        """JSON rendering of the ancestor chain down to the focused comment.

        Returns a pretty-printed JSON array containing the focused topic
        with only the comments in the /c/ chain (the conversation leading
        to the mention).  The deepest node has ``"current": true``.
        If there's no focus, returns an empty string.
        """
        t = self.topic
        if t is None:
            return ""

        # Build a pruned tree: only include comments in the /c/ chain
        base = self._base_fqnp
        is_topic_current = len(self._comment_chain) == 1
        topic_fqnp = f"{base}/c/{t.ref}"

        result: Dict[str, Any] = {
            "ref": t.ref,
            "fqnp": topic_fqnp,
            "author": t.creator,
            "message": t.message,
            "audience": t.audience,
            "created": t.created,
            "updated": t.updated,
            "edited": t.edited,
            "num_comments": t.num_comments,
            "children": [],
        }
        if is_topic_current:
            result["current"] = True

        # Walk the /c/ chain to build the ancestor path
        if len(self._comment_chain) >= 2:
            parent_dict = result
            parent_fqnp = topic_fqnp
            comments = t.comments
            for i, ref in enumerate(self._comment_chain[1:]):
                for c in comments:
                    if c.ref == ref:
                        is_last = i == len(self._comment_chain) - 2
                        comment_fqnp = f"{parent_fqnp}/c/{c.ref}"
                        child: Dict[str, Any] = {
                            "ref": c.ref,
                            "fqnp": comment_fqnp,
                            "author": c.creator,
                            "message": c.message,
                            "created": c.created,
                            "updated": c.updated,
                            "edited": c.edited,
                            "children": [],
                        }
                        if is_last:
                            child["current"] = True
                        parent_dict["children"].append(child)
                        parent_dict = child
                        parent_fqnp = comment_fqnp
                        comments = c.replies
                        break

        return json.dumps([result], indent=2)

    # -- Sync interface --

    @property
    def _var_lookup(self) -> Optional[Dict[str, Dict[str, Any]]]:
        """Build a var lookup dict from loaded VDE vars."""
        from ._topics import _build_var_lookup

        if not self._raw_vars or self._parsed.is_group:
            return None
        return _build_var_lookup(self._raw_vars, self._user, self._vis_type or "", self._vis_id or "")

    @property
    def txt(self) -> str:
        """ANSI-rendered thread listing."""
        from ._topics import render_topics

        self._load()
        username = self.me
        api_root = self._config.api_root
        session = self._session if hasattr(self, "_session") else None
        return render_topics(
            self._raw_topics or [],
            me=username,
            var_lookup=self._var_lookup,
            session=session,
            api_root=api_root,
        )

    @property
    def ansi(self) -> str:
        """ANSI-rendered thread listing (alias for txt)."""
        return self.txt

    def reply(self, text: str, title: Optional[str] = None) -> None:
        """Post a reply at the current focus point.

        Args:
            text: The message body.
            title: Optional slug for the comment. Auto-generated if omitted.

        Raises:
            Novem409: a comment with this slug already exists with different
                text (e.g. a concurrent writer won the race), or the slug
                belongs to a deleted comment. Repeating a reply with the same
                text is a no-op.
        """
        self._do_reply(text, title)

    # -- Async interface --

    async def aload(self) -> None:
        """Async: pre-load the topic tree."""
        await asyncio.to_thread(self._load)

    async def atxt(self) -> str:
        """Async: ANSI-rendered thread listing."""
        from ._topics import render_topics

        await self.aload()
        username = self.me
        api_root = self._config.api_root
        session = self._session if hasattr(self, "_session") else None
        return render_topics(
            self._raw_topics or [],
            me=username,
            var_lookup=self._var_lookup,
            session=session,
            api_root=api_root,
        )

    async def areply(self, text: str, title: Optional[str] = None) -> None:
        """Async: post a reply."""
        await asyncio.to_thread(self._do_reply, text, title)

    # -- Internal --

    def _fetch_raw_topics(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        from ._topics import NovemGQL, _fetch_group_topics_gql, _fetch_vde_topics_gql

        gql_kwargs: Dict[str, Any] = {}
        if hasattr(self, "token"):
            gql_kwargs["token"] = self.token
        if hasattr(self, "_api_root"):
            gql_kwargs["api_root"] = self._api_root

        gql = NovemGQL(**gql_kwargs)
        p = self._parsed

        if p.is_group:
            topics, username = _fetch_group_topics_gql(
                gql,
                group_name=p.group_name or "",
                group_type=p.group_type or "",
                parent=p.org or p.user or "",
            )
            self._me = username
            return topics, []

        topics, vde_vars, username = _fetch_vde_topics_gql(
            gql, self._vis_type or "", self._vis_id or "", author=self._user
        )
        self._me = username
        return topics, vde_vars

    def _do_reply(self, text: str, title: Optional[str] = None) -> str:
        """Post a reply and return the API path of the created comment."""
        base = self._threads_base
        slug = title or _gen_slug()
        username = self.me
        my_ref = f"@{username}~{slug}"
        is_topic = False

        # Walk the full comment chain to reply under the correct parent
        if self._comment_chain:
            # Build parent path using full @user~slug refs
            parent = f"{base}/{self._comment_chain[0]}"
            for seg in self._comment_chain[1:]:
                parent += f"/comments/{seg}"
            # Create uses bare slug, subsequent writes use @username~slug
            create_path = f"{parent}/comments/{slug}"
            full_path = f"{parent}/comments/{my_ref}"
        else:
            # No focus — reply to latest topic, or create new one
            self._load()
            if self._topics:
                create_path = f"{base}/{self._topics[0].ref}/comments/{slug}"
                full_path = f"{base}/{self._topics[0].ref}/comments/{my_ref}"
            else:
                create_path = f"{base}/{slug}"
                full_path = f"{base}/{my_ref}"
                is_topic = True

        msg_path = f"{full_path}/msg"

        # The create carries the text, so the comment never exists without
        # its message and two racing writers cannot overwrite each other.
        # A comment create stores the body as the message. A topic create
        # reads a body that parses as JSON as a structured payload and keeps
        # only its "message", so text such as `42` or `{"a": 1}` would be
        # lost: wrap it in that payload.
        if is_topic:
            content_type, body = "application/json", json.dumps({"message": text})
        else:
            content_type, body = "text/plain", text
        r = self._session.put(
            f"{self._api_root}{create_path}",
            headers={"Content-type": content_type},
            data=body.encode("utf-8"),
        )
        if r.ok:
            return full_path
        if r.status_code != 409:
            raise_on_response(r)

        # 409: a comment with this slug exists. Repeating our own reply is a
        # no-op; anything else is a conflict the caller has to resolve.
        existing = self.read(msg_path)
        if existing.strip() == text.strip():
            return full_path
        if not existing.strip():
            # created without a message (an older client creates first and
            # writes after); finishing that write is safe
            self.write(msg_path, text)
            return full_path
        if self._is_deleted(full_path):
            raise Novem409(f"{full_path} belongs to a deleted comment; use another title")
        raise Novem409(f"{full_path} already exists with different text")

    def _is_deleted(self, comment_path: str) -> bool:
        """A deleted comment keeps its slug, with a read-only message."""
        try:
            entries = json.loads(self.read(f"{comment_path}/"))
        except (NovemException, ValueError):
            return False
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and entry.get("name") == "msg":
                return "POST" not in entry.get("actions", [])
        return False


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------


def _import_mcp(symbol: str) -> Any:
    """Resolve an mcp symbol across the v1/v2 module split.

    mcp 2.x moved mcp.server.fastmcp to mcp.server.mcpserver and renamed
    FastMCP to MCPServer. Both spellings are tried so an installed 2.x is not
    reported as a missing dependency, which is what a bare ImportError here
    used to claim -- ModuleNotFoundError is an ImportError.
    """
    v2_name = {"FastMCP": "MCPServer"}.get(symbol, symbol)
    for module, name in (("mcp.server.fastmcp", symbol), ("mcp.server.mcpserver", v2_name)):
        try:
            return getattr(importlib.import_module(module), name)
        except (ImportError, AttributeError):
            continue
    raise ImportError('The "mcp" extra is required. Install with: pip install novem[mcp]')


def _check_mcp_deps() -> Any:
    return _import_mcp("FastMCP")


def _fmt_comment(c: Comment, indent: int = 0) -> str:
    """Plain-text comment formatter (no ANSI — intended for LLM consumption)."""
    prefix = "  " * indent
    header = f"{prefix}@{c.creator} ({c.ref})"
    if c.edited:
        header += " [edited]"
    if c.deleted:
        header += " [deleted]"
    lines = [header]
    for line in c.message.splitlines():
        lines.append(f"{prefix}  {line}")
    for r in c.replies:
        lines.append(_fmt_comment(r, indent + 1))
    return "\n".join(lines)


def _fmt_topic(t: Topic) -> str:
    """Plain-text topic formatter (no ANSI — intended for LLM consumption)."""
    header = f"Topic {t.ref} by @{t.creator} [{t.status}]"
    if t.num_comments:
        header += f" ({t.num_comments} comments)"
    lines = [header]
    for line in t.message.splitlines():
        lines.append(f"  {line}")
    for c in t.comments:
        lines.append(_fmt_comment(c, 1))
    return "\n".join(lines)


def _fmt_topics(topics: List[Topic]) -> str:
    if not topics:
        return "No topics found."
    return "\n\n".join(_fmt_topic(t) for t in topics)


_DOCS_MARKDOWN_COMMENTS = """\
Novem comments support the following markdown syntax:

Inline:
  **bold**              Bold text
  *italic*              Italic text
  ~~strikethrough~~     Strikethrough text
  `code`                Inline code
  [text](url)           Link (url must start with http://, https://, or /)
  ^text^                Superscript
  ~text~                Subscript (use ~~ for strikethrough)
  @username             Mention a user

Block-level:
  # Heading             Headings (# through ######)
  > quote               Blockquote (can span multiple lines)
  - item                Unordered list (- or *)
  ---                   Horizontal rule
  ^^ text               Footer (small, muted text — can span multiple ^^ lines)
  ```lang               Fenced code block (language label is optional)
  code
  ```

Novem-specific embeds:
  {/u/<user>/p/<plot>/v/<var>}    Embed a live VDE variable value inline
  ![alt](/u/<user>/p/<plot>)      Embed a visualisation (must be on its own line)
  Supported vis types: p (plots), g (grids), m (mails), d (docs)

Not supported: ordered lists, tables, images.
"""


def MCP(fqnp: str, **kwargs: Any) -> Any:
    """Create an in-process MCP server scoped to a comment thread.

    This is **not** a standalone MCP server — it returns a ``FastMCP``
    instance meant to be embedded directly into an agentic workflow
    (e.g. a Claude agent, LangChain pipeline, or custom loop).  The
    server exposes tools for reading the conversation tree and posting
    replies, so any MCP-aware agent can interact with novem comments
    out of the box.

    The typical use-case is ``pip install novem[mcp]`` and then wiring
    the server into your agent's tool set with a few lines of code::

        from novem.comments import MCP

        # Create a server focused on a specific thread / mention
        server = MCP("/u/alice/p/dash/c/@bob~question")

        # Option 1 — run as stdio MCP server (for MCP-native clients)
        server.run()

        # Option 2 — get Anthropic-API-shaped tool defs for direct use
        tools = await server.api_tools()
        # … pass *tools* to your Claude API / agent-SDK call

    Exposed tools (prefixed with ``novem_`` to avoid collisions when
    combining multiple MCP servers):
        * ``novem_get_thread_context`` — full conversation tree (plain text)
        * ``novem_list_topics`` — one-line summary per topic
        * ``novem_get_topic`` — single topic with nested comments
        * ``novem_get_vis_info`` — metadata about the parent visualisation
        * ``novem_get_vis_screenshot`` — PNG render of the visualisation
        * ``novem_reply`` — post (or update) a reply at the focus point

    Args:
        fqnp: Fully Qualified Name Path pointing to a visualisation,
              group, or a specific comment, e.g.
              ``/u/alice/p/dash/c/@bob~question/c/@carol~reply``.
        **kwargs: Passed through to :class:`Context`
                  (``config_profile``, ``token``, ``config_path``, …).

    Returns:
        A ``FastMCP`` server instance ready to ``.run()`` or to be
        queried for tool definitions via ``await server.api_tools()``.
    """
    FastMCP = _check_mcp_deps()

    parsed = _parse_fqnp(fqnp)
    ctx = Context(fqnp, **kwargs)

    # Build a short human-readable label for the server
    if parsed.is_vis:
        label = f"{parsed.vis_type}/{parsed.vis_id}"
    elif parsed.is_group:
        label = f"group/{parsed.group_name}"
    else:
        label = parsed.owner
    server = FastMCP(f"novem-comments ({label})")

    # -- Anthropic SDK helper -------------------------------------------

    async def api_tools() -> List[Dict[str, Any]]:
        """Return tools in Anthropic API format."""
        mcp_tools = await server.list_tools()
        return [
            {
                "name": t.name,
                "description": t.description or "",
                # mcp 2.x renamed the field to input_schema
                "input_schema": getattr(t, "input_schema", None) or t.inputSchema,
            }
            for t in mcp_tools
        ]

    server.api_tools = api_tools  # type: ignore[attr-defined]
    server.on_reply = None  # type: ignore[attr-defined]
    server.reply_slug = None  # type: ignore[attr-defined]
    server.ctx = ctx  # type: ignore[attr-defined]

    # -- read-only tools ------------------------------------------------

    @server.tool()
    def novem_get_thread_context() -> str:
        """Get the full conversation thread as plain text.

        Returns every topic and its nested comments for the visualization
        or group that this server is scoped to.
        """
        return _fmt_topics(ctx.topics)

    @server.tool()
    def novem_list_topics() -> str:
        """List topics with a one-line summary each.

        Use this for an overview before drilling into a specific topic.
        """
        lines: List[str] = []
        for t in ctx.topics:
            preview = t.message.replace("\n", " ")[:120]
            lines.append(f"- {t.ref} by @{t.creator} [{t.status}] ({t.num_comments} comments): {preview}")
        return "\n".join(lines) or "No topics found."

    @server.tool()
    def novem_get_topic(ref: str) -> str:
        """Get a single topic and its full comment tree.

        Args:
            ref: Topic reference, e.g. ``@user1~my-topic``.
        """
        for t in ctx.topics:
            if t.ref == ref:
                return _fmt_topic(t)
        return f"Topic {ref} not found."

    @server.tool()
    def novem_get_vis_info() -> str:
        """Get metadata about the visualization this thread belongs to.

        Returns type, owner, and id.  Only available when the FQNP
        points to a visualization (plot, grid, mail, …).
        """
        if not parsed.is_vis:
            return "This FQNP does not reference a visualization."
        lines = [
            f"type: {parsed.vis_type}",
            f"id: {parsed.vis_id}",
            f"owner: {parsed.owner}",
        ]
        # Try to read title/caption from the API
        try:
            prefix = f"users/{parsed.user}/" if parsed.user else ""
            base = f"{prefix}vis/{parsed.vis_type}/{parsed.vis_id}"
            for prop in ("name", "caption", "description"):
                val = ctx.read(f"{base}/config/{prop}")
                if val:
                    lines.append(f"{prop}: {val}")
        except Exception:
            pass
        return "\n".join(lines)

    @server.tool()
    def novem_get_vis_screenshot() -> Any:
        """Get a PNG screenshot of the visualization being discussed.

        Returns the rendered image so you can see exactly what users
        are looking at.  Only available when the FQNP points to a
        visualization (plot, grid, mail, …).
        """
        Image = _import_mcp("Image")

        if not parsed.is_vis:
            return "This FQNP does not reference a visualization."
        try:
            # Reverse lookup: "plots" -> "p"
            type_letter = next((k for k, v in _TYPE_MAP.items() if v == parsed.vis_type), None)
            if not type_letter:
                return f"Unknown vis type: {parsed.vis_type}"
            url = f"{ctx._api_root}u/{parsed.owner}/{type_letter}/{parsed.vis_id}/img"
            resp = ctx._session.get(url)
            if resp.status_code != 200:
                return f"Failed to fetch screenshot (HTTP {resp.status_code})."
            return Image(data=resp.content, format="png")
        except Exception as e:
            return f"Failed to fetch screenshot: {e}"

    # -- write tool -----------------------------------------------------

    _reply_path: Optional[str] = None

    @server.tool()
    def novem_reply(text: str) -> str:
        """Reply to the comment or topic that triggered this context.

        The first call creates a new comment. Subsequent calls update
        the same comment — use this to post an initial reply quickly
        and then refine it, or to provide progress updates.

        Args:
            text: The message body (plain text or markdown).
        """
        nonlocal _reply_path
        if server.on_reply:  # type: ignore[attr-defined]
            text = server.on_reply(text)  # type: ignore[attr-defined]
        try:
            if _reply_path:
                # Update existing reply
                ctx.write(f"{_reply_path}/msg", text)
                return "Reply updated."
            else:
                # Before creating a new reply, re-check the thread to see
                # if another handler already replied (race condition dedup).
                ctx.reload()
                if ctx.has_my_reply:
                    existing = ctx._my_replies_summary()
                    return (
                        f"A reply from '{ctx.me}' already exists on this comment:\n\n"
                        f"{existing}\n\n"
                        "Do NOT reply again unless there is an obvious error to correct."
                    )
                # Create new reply
                slug = server.reply_slug  # type: ignore[attr-defined]
                _reply_path = ctx._do_reply(text, title=slug)
                server._reply_path = _reply_path  # type: ignore[attr-defined]
                return "Reply posted."
        except Exception as e:
            return f"Reply failed: {e}"

    return server


MCP.DOCS_MARKDOWN_COMMENTS = _DOCS_MARKDOWN_COMMENTS  # type: ignore[attr-defined]
