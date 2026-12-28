"""Distinguish a new deliverable from an existing source or explicitly issued template."""
from pathlib import PurePosixPath
import re

_TEMPLATE=re.compile(
    r'\b(?:submit|deliver|save|write|create|complete|update|edit|script at|file at)'
    r'\s+(?:as\s+|to\s+|the\s+)?[\x60"\x27]?((?:output|submission)/[\w./-]+\.\w+|/?app/[\w.-]+\.\w+)\b',re.I)

class WorkProducts:
    def __init__(self,instruction,sources,explicit,*,capture_paths=()):
        self.capture=tuple(capture_paths)
        for target in self.capture:
            if (not isinstance(target,str) or not target.startswith("/") or target=="/"
                or str(PurePosixPath(target))!=target.removesuffix("/")
                or ".." in PurePosixPath(target).parts):
                raise ValueError("Invalid collection target")
        self.sources=frozenset(sources)
        self.explicit=frozenset(explicit)
        self.writable=set()
        for match in _TEMPLATE.finditer(instruction):
            relative=match[1]
            if relative.startswith('/app/'):
                choices=[f for f in self.sources if f==relative]
            else:
                choices=[f for f in self.sources if f.endswith('/'+relative)]
            if len(choices)==1:
                self.writable.add(choices[0])

    def guidance(self):
        if not self.capture:
            return ""
        message="Only these locations are collected (trailing slash denotes a directory): "+", ".join(self.capture)
        if "/app/files/" in self.capture:
            message+=". Relative output/ means /app/files/output/."
        return message

    def allow(self,paths):
        """Validate manifest paths. Python itself runs as a disposable task user."""
        allowed=set(self.explicit)
        for p in paths:
            if not isinstance(p,str) or not p.isprintable() or '\\' in p:
                raise ValueError('invalid task path')
            path=PurePosixPath(p)
            if (str(path)!=p or any(part.startswith('.') for part in path.parts)
                or (p not in self.explicit and not p.startswith(('/filesystem/','/app/output/','/app/files/')))):
                raise ValueError('outside task output roots')
            if self.capture and not any(p.startswith(t) if t.endswith("/") else p==t for t in self.capture):
                raise ValueError("Uncollected artifact "+p+". "+self.guidance())
            if p in self.sources and p not in self.writable:
                raise ValueError('source is not an explicitly issued template')
            allowed.add(p)
        return sorted(allowed)
