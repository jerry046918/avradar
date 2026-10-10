# HTML Sanitizer Design (Dev Tooling)

## Goal

Provide a standalone script that converts fetched (or browser-saved) pages from AV metadata
sites into a sanitized structural skeleton: DOM structure, tag names, class/id attribute
names and other structural hints are preserved, while all potentially sensitive content
(actual text, media URLs, attribute values carrying page data) is replaced with placeholders.

Purpose: allow LLM-assisted crawler development against page *structure* instead of page
*content*, minimizing exposure to adult content and thus the risk of LLM-provider content
blocks.

## Context

- AVRadar crawlers (`avradar/web/*.py`) parse pages with lxml xpath. When a site changes
  its layout, the fix workflow is: fetch the live page, inspect structure, update xpaths.
- Crawlers contain 64 `text()='...'` xpath predicates (fanza 16, javdb 9, mgstage 9,
  prestige 9, ...). Label text is part of the xpath contract — a purely structural skeleton
  without label text would make these xpaths undevelopable.
- Detail pages are commonly 500 KB–1 MB of HTML; script/style payloads account for most of
  the bulk. Raw pages cannot be fed to an LLM context window even after sanitization unless
  those payloads are neutralized.
- Some sites require login state or JS rendering (javdb cookies, Cloudflare challenges);
  those cannot be fetched by a plain script — the user saves the page from a browser and
  feeds the file to the sanitizer instead.

## Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Architecture | Standalone root-level script `sanitize_page.py` | Follows existing dev-script habit (`diagnose_all_sites.py`); no import of `avradar` package avoids config-load side effects (external `config.yml`) |
| Dependencies | `lxml` + `requests` only | Both already project dependencies; script stays usable even when project code is broken |
| Input | URL (fetched via `requests`, proxy `127.0.0.1:7897` by default, `--proxy`/`--no-proxy` to override) OR local file path | URL path for reachable sites; saved-file path covers login/CF/JS-rendered sites |
| Text handling | Whitelist of exact-match label texts kept verbatim; everything else → `⟨text:N⟩` (N = char length) | Preserves developability of `text()=` xpaths; length keeps layout information |
| Label whitelist seed | Auto-extracted at runtime by grepping `text()='...'` literals from `avradar/web/*.py`, merged with a built-in base list and CLI `--label` additions; grep failure degrades to base list silently | Single source of truth: the crawlers themselves define which labels matter |
| URL attributes | `href`, `src`, `srcset`, `action`, `poster`, and `data-*` names ending in `-src`/`-url`/`-original`/`-bg`: keep `scheme + host + path` (userinfo stripped from netloc), replace last path segment with `⟨seg⟩`, keep query param names with values replaced by `⟨qp⟩`. `srcset` entries: descriptor tokens kept only if matching `^\d*\.?\d+[xwh]$` (case-insensitive), other tokens → `⟨text:N⟩`. Unparseable URL values (e.g. malformed IPv6) → whole value becomes `⟨text:N⟩` | URL shape (domains, path depth) is needed for scraper logic; slugs/filenames are content. Lazy-load `data-src` etc. carry image URLs whose shape matters for cover scraping, so they follow the URL rule, not the data-* text rule. Userinfo is credential-shaped content; junk tokens and malformed URLs must not leak or crash |
| Structural attributes | `class`, `id`, `name`, `for`, `type`, `rel`, `role` kept verbatim | xpath depends on them |
| Content attributes | `alt`, `title`, `style`, `content`, `value`, and all other `data-*` values → `⟨text:N⟩` | Values carry page data, names stay structural |
| `<script>`/`<style>` | Element node kept, inner content replaced by `⟨js:N⟩` / `⟨css:N⟩` | Structure intact (per user requirement); bulk neutralized |
| HTML comments | Removed | Can carry sensitive text, never structural |
| Whitespace-only text nodes | Normalized to a single space | Preserves inline spacing semantics |
| Node deletion/collapsing | None — every element node preserved | User requirement: complete sanitized HTML, structure lossless |
| Output | Single UTF-8 file, default name: `skeleton/<host>_<timestamp>.html` for URL inputs (host without `www.`), `skeleton/<file-stem>_<timestamp>.html` for local-file inputs (input filename without extension); pretty-printed after sanitization, `--output` to override; first line is provenance comment `<!-- sanitized: URL | date | v1 -->` | File stays on disk for the LLM to read in chunks (Claude Code Read tool); pretty-print is safe because text is already placeholder-ized |
| Bonus flag | `--xpath EXPR` (repeatable): evaluate given xpaths against the sanitized tree, print match counts + brief match summary | Directly answers "which of my xpaths still hit" during debugging |

## Sanitization Rules (normative)

For an lxml-parsed tree, applied via a single recursive walk:

1. **Element nodes**: keep all. Attribute processing per table above.
2. **Text / tail nodes**: exact-match (after `strip()`) against whitelist → keep original;
   otherwise replace with `⟨text:N⟩` where N is the original char count. Whitespace-only
   nodes collapse to one space. Empty stays empty.
3. **Comments / PIs**: dropped.
4. **Script/style text**: forced placeholder regardless of whitelist (JSON-LD included —
   it embeds full metadata).
5. **Provenance header**: prepend `<!-- sanitized: <source-url-or-file> | ISO timestamp | rules v1 -->`.

Placeholder syntax uses `⟨⟩` (mathematical angle brackets) so it can never collide with
HTML syntax or be confused with real content.

## CLI

```
uv run python sanitize_page.py <url-or-file> [<url-or-file> ...]
    [--output PATH]            # default skeleton/<host>_<YYYYMMDD-HHMMSS>.html
    [--proxy URL]              # default http://127.0.0.1:7897
    [--no-proxy]               # direct connection
    [--label TEXT ...]         # extra whitelist labels, repeatable
    [--xpath EXPR ...]         # xpaths to test against sanitized tree, repeatable
```

Multiple inputs are processed sequentially, each producing one output file.

## Error Handling

- URL fetch failure (timeout, TLS reset, non-200): print concise verdict to stderr
  (reusing the classification style of `diagnose_all_sites.py`), continue with next input,
  exit code 1 if all inputs failed.
- Local file missing / not parseable as HTML: error message, continue with next input.
- Whitelist grep of `avradar/web/*.py` failure (directory absent): fall back to built-in
  base list (識別碼 / 發行日期 / 導演 / 制作商 / 發行商 / 系列 / 演員 / 出演者 and
  common EN/JA equivalents), no error.

## Testing

`unittest/test_sanitize_page.py` — pure offline unit tests against small synthetic HTML
fixtures (no network):

- whitelist label kept verbatim; non-whitelist text → `⟨text:N⟩` with correct N
- tail text sanitized (javbus reads dates from `.tail`)
- URL attribute: scheme/host/path kept, last segment `⟨seg⟩`, query param names kept with values as `⟨qp⟩`; URL-valued `data-*` (e.g. `data-src`) follows URL rule, other `data-*` values follow text rule
- structural attributes kept; content attributes placeholder-ized
- script/style element kept with `⟨js:N⟩` / `⟨css:N⟩`
- comments removed; whitespace-only text normalized
- `--label` additions respected
- `--xpath` evaluation reports match counts
- provenance header present

The test imports the root-level script via an explicit `sys.path` insertion of the repo
root (project's editable install covers `avradar` only, not root-level modules).

## Out of Scope

- Browser automation / JS rendering (browser "save page as" covers this)
- Cloudflare bypass (reusing `avradar.web.base` was rejected to keep the script decoupled)
- Integration into WebUI or the scraping pipeline (dev-time tool only)
- Image sanitization beyond URL placeholders

## v2 增补（2026-10-10：实测泄漏修复）

实测 en.jav321.com 骨架仍触发内容过滤——v1 规则只脱敏了文本与路径内容，三类**结构性残留**携带成人行业词根穿过防线：

1. 域名本身（`en.jav321.com`、`pics.dmm.co.jp`、`js.juicyads.com` 等——"jav/dmm/juicy" 即行业词根）
2. `<meta name>` 广告校验名（`juicyads-site-verification`、`trafficjunky-site-verification`、`ero_verify`）
3. 溯源注释与输出文件名里的原始 URL/host

v2 三层纵深：

- **host 代称化**：URL 规则中 host → `⟨hostN⟩`（N=首次出现顺序，同域稳定同编号）。真实映射写入伴随文件 `*.map.txt`（与骨架同 stem，不进 LLM 视野），含原始输入 URL。
- **meta 的 `name` 属性值一律占位**（广告校验名对解析无用）；`<input name>` 等其它标签不受影响。结构性属性值在保留前先过词根检查（如 `class="ero-banner"` → 占位）。
- **敏感词根兜底**：`SENSITIVE_ROOTS`（ero/porn/jav/juicy/junky/sex/xxx/adult/fuck/tits/nude/naked/hentai/milf/dmm/fanza/arzon/airav/avsox/mgstage/prestige-av/av-wiki/getchu/gyutto/fc2）+ 安全子串例外（javascript/java/hero，防止 "jav"/"ero" 误杀）。属性值命中即占位；序列化后对全文再扫一遍，残留 token 替换为 `⟨masked:N⟩` 并打 `[WARN]`。

溯源注释与默认输出文件名同样脱敏（URL→代称+⟨seg⟩；本地文件名去 CJK 与词根）。验证：对 v1 泄漏文件二次脱敏，全部词根零残留。
