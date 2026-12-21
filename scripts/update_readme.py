#!/usr/bin/env python3
from pathlib import Path
import re
from datetime import date

REPO_DIR = Path("/mnt/data/Projects/daily-agent-skills-factory-2.0")
SKILLS_DIR = REPO_DIR / "skills"
README_PATH = REPO_DIR / "README.md"

def parse_frontmatter(md_path: Path) -> tuple[str, str]:
    text = md_path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    name = md_path.parent.name
    description = "No description provided."
    if match:
        block = match.group(1)
        name_m = re.search(r"^name:\s*(.+)$", block, re.MULTILINE)
        desc_m = re.search(r"^description:\s*(.+)$", block, re.MULTILINE)
        if name_m:
            name = name_m.group(1).strip().strip('"\'')
        if desc_m:
            description = desc_m.group(1).strip().strip('"\'')
    return name, description

def main() -> None:
    SKILLS_DIR.mkdir(exist_ok=True)
    skill_files = sorted(SKILLS_DIR.glob("*/SKILL.md"))

    rows = []
    for sf in skill_files:
        name, desc = parse_frontmatter(sf)
        rel_path = sf.relative_to(REPO_DIR).as_posix()
        safe_desc = desc.replace("|", "\\|")
        rows.append(f"| `{name}` | {safe_desc} | [SKILL.md]({rel_path}) |")

    table = "\n".join(rows) if rows else "| — | No skills generated yet | — |"

    readme = f"""# daily-agent-skills-factory-2.0

An autonomous AI-powered Agent Skills generation engine powered by Anthropic's open-source `skill-creator` specification and Antigravity CLI (Hydrogen).

- **Total Skills:** {len(rows)}
- **Last Updated:** {date.today().isoformat()}

## Skills Catalog

| Skill | Description | File |
| :--- | :--- | :--- |
{table}
"""
    README_PATH.write_text(readme, encoding="utf-8")
    print(f"Updated README.md with {len(rows)} skills.")

if __name__ == "__main__":
    main()
