"""Download a pinned set of Kubernetes documentation pages and convert them to plain Markdown.

The Kubernetes documentation is licensed under CC BY 4.0. Hugo front matter and shortcodes
are removed; the prose is otherwise unchanged. Run from the repository root:

    python eval/scripts/build_corpus.py
"""

import re
import sys
import urllib.request
from pathlib import Path

COMMIT = "7c81c4a67b17aa329f277a53b9e9111fb03b0ede"
RAW = f"https://raw.githubusercontent.com/kubernetes/website/{COMMIT}/content/en/docs/"
PUBLIC = "https://kubernetes.io/docs/"

PAGES = {
    "horizontal-pod-autoscale": "concepts/workloads/autoscaling/horizontal-pod-autoscale.md",
    "cron-jobs": "concepts/workloads/controllers/cron-jobs.md",
    "jobs": "concepts/workloads/controllers/job.md",
    "statefulset": "concepts/workloads/controllers/statefulset.md",
    "storage-classes": "concepts/storage/storage-classes.md",
    "persistent-volumes": "concepts/storage/persistent-volumes.md",
    "taints-and-tolerations": "concepts/scheduling-eviction/taint-and-toleration.md",
    "assign-pod-node": "concepts/scheduling-eviction/assign-pod-node.md",
    "network-policies": "concepts/services-networking/network-policies.md",
    "operator-pattern": "concepts/extend-kubernetes/operator.md",
    "init-containers": "concepts/workloads/pods/init-containers.md",
    "resource-management": "concepts/configuration/manage-resources-containers.md",
    "ingress-controllers": "concepts/services-networking/ingress-controllers.md",
    "secrets": "concepts/configuration/secret.md",
    "probes": "concepts/workloads/pods/probes.md",
    "rbac": "reference/access-authn-authz/rbac.md",
    "components": "concepts/overview/components.md",
    "work-queue-fine-parallel": "tasks/job/fine-parallel-processing-work-queue.md",
}

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)
TITLE = re.compile(r'^title:\s*"?(.+?)"?\s*$', re.M)
GLOSSARY = re.compile(r'\{\{<\s*glossary_tooltip\s+[^>]*?text="([^"]+)"[^>]*>\}\}')
GLOSSARY_TERM = re.compile(r'\{\{<\s*glossary_tooltip\s+[^>]*?term_id="([^"]+)"[^>]*>\}\}')
GLOSSARY_DEFINITION = re.compile(r"\{\{<\s*glossary_definition[^>]*>\}\}")
SHORTCODE = re.compile(r"\{\{[<%].*?[%>]\}\}", re.S)
HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
LINK = re.compile(r"\[([^\]]+)\]\((?:[^()]|\([^)]*\))*\)")
ANCHOR = re.compile(r"\s*\{#[\w-]+\}")
BLANK_LINES = re.compile(r"\n{3,}")


def clean(markdown: str) -> str:
    title = None
    match = FRONT_MATTER.match(markdown)
    if match:
        title_match = TITLE.search(match.group(1))
        title = title_match.group(1) if title_match else None
        markdown = markdown[match.end() :]

    markdown = HTML_COMMENT.sub("", markdown)
    markdown = GLOSSARY.sub(r"\1", markdown)
    markdown = GLOSSARY_TERM.sub(lambda m: m.group(1).replace("-", " "), markdown)
    markdown = GLOSSARY_DEFINITION.sub("", markdown)
    markdown = SHORTCODE.sub("", markdown)
    markdown = LINK.sub(r"\1", markdown)
    markdown = ANCHOR.sub("", markdown)
    lines = [line.rstrip() for line in markdown.splitlines()]
    body = BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()
    return f"# {title}\n\n{body}\n" if title else f"{body}\n"


def main(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    attribution = [
        "# Corpus attribution\n",
        "These files are derived from the Kubernetes documentation",
        f"(https://github.com/kubernetes/website, commit `{COMMIT}`),",
        "© The Kubernetes Authors, licensed under",
        "[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).",
        "Changes: Hugo front matter, shortcodes, HTML comments and link targets were removed",
        "by `eval/scripts/build_corpus.py`; the prose is otherwise unmodified.\n",
        "| File | Source |",
        "| --- | --- |",
    ]
    for name, path in PAGES.items():
        with urllib.request.urlopen(RAW + path, timeout=30) as response:
            text = response.read().decode("utf-8")
        (out_dir / f"{name}.md").write_text(clean(text), encoding="utf-8", newline="\n")
        public = PUBLIC + path.removesuffix(".md").removesuffix("/_index") + "/"
        attribution.append(f"| `{name}.md` | {public} |")
        print(f"{name}.md")
    (out_dir / "ATTRIBUTION.md").write_text(
        "\n".join(attribution) + "\n", encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("eval/corpus"))
