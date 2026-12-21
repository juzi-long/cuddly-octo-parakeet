# Slide plan schema

A plan is a JSON object `{"slides": [...]}`, one entry per slide, in order.

## Fields per slide

| field | required | meaning |
|---|---|---|
| `title` | yes | page title, written into the title placeholder |
| `kind` | no | `cover` / `content` / `section` / `summary` / `end`; drives layout selection (TITLE / OBJ / SEC_HDR) |
| `layout_name` | no | exact template layout name to force (overrides `kind`) |
| `claim` | recommended | one-line page-level assertion, first body paragraph |
| `bullets` | no | list of body lines |
| `evidence` | recommended | locators this page relies on: `"Figure 1"`, `"Table 2"`, `"Section 3.2"`, `"Smith et al., 2023"`, `"page 5"` |
| `figure` | no | image path (absolute or relative to input dir) placed uniformly scaled into a picture/content placeholder |
| `notes` | no | speaker notes text |

## Rules

1. Every locator in `claim`/`bullets`/`evidence` must exist in the source
   text; the evidence map flags unknown ones as `unsupported_locators`.
2. Numbers (91.2%, 1200, ...) on a slide must appear in the source; otherwise
   they are listed in `unverified_numbers` for that slide.
3. Cover slides: put the presenter line in `bullets` (goes to the subtitle
   placeholder); keep `claim` empty.
4. Do not squeeze: if content does not fit, split into two slides or cut.

## Example

```json
{"slides": [
 {"title": "研究问题", "kind": "content",
  "claim": "论文研究 X 的可扩展性瓶颈（Smith et al., 2023）",
  "bullets": ["Figure 1 给出整体流程", "问题在 1000+ 节点时出现"],
  "evidence": ["Figure 1", "Section 1"],
  "notes": "先讲问题再讲为什么现有方法不够"}}
]}
```
