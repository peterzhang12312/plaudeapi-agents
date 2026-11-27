```json
{
  "slug": "design-search-planner",
  "name": "Design search planner",
  "summary": "Plans a prior-design search for a product: classification, search terms, and the public databases to check.",
  "category": "ip",
  "jurisdiction": "multi",
  "added": "2026-11-27",
  "week": "2026-W48",
  "version": "1.0.0",
  "has_scripts": false,
  "advice_class": "legal",
  "published": true,
  "repo_path": "skills/design-search-planner"
}
```

- `slug`: the folder name; pattern `^[a-z][a-z0-9]*(-[a-z0-9]+)*$`, 3 to 48 characters.
- `name`: the display name; equals the `# ` heading of `SKILL.md`.
- `summary`: one sentence, 40 to 160 characters.
- `category`: one of `ip`, `contracts`, `corporate`, `employment`, `litigation`, `compliance`, `trade`, `immigration`, `privacy`, `general`.
- `jurisdiction`: one of `US`, `EU`, `UK`, `CN`, `multi`; equals `metadata.jurisdiction` in `SKILL.md`.
- `added`: a real date, `YYYY-MM-DD`; equals `metadata.added`.
- `week`: pattern `^\d{4}-W\d{2}$`.
- `version`: pattern `^\d+\.\d+\.\d+$`; equals `metadata.version`.
- `has_scripts`: boolean; true when the skill's `scripts/` folder holds a file.
- `advice_class`: one of `none`, `legal`, `medical`, `financial`; equals `metadata.advice_class`. Every skill in practice is `legal`; the checker supports all four.
- `published`: boolean; false means the entry is kept and no page is built for it.
- `repo_path`: equals `skills/<slug>`.

The plugin version is `0.<number of weekly batches released>.0`; `plugin.json` and `marketplace.json` carry the same value.
