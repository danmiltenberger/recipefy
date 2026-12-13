#!/usr/bin/env python3
"""
recipe_pdf.py - turn a recipe JSON file into a one-page, two-column PDF
(grocery list on the left, recipe steps on the right) using LaTeX.

How it works
------------
1. Load and validate the JSON.
2. Work out each step's Duration (minutes) and running Elapsed time (H:MM).
   Sort the ingredients into grocery-store sections (see categorize.py and
   ingredient_categories.json).
3. Escape the text for LaTeX and turn it into LaTeX snippets (build_* functions).
4. Drop the snippets into a LaTeX template (TEMPLATE below).
5. Compile with pdflatex. The template measures its own content and reports
   whether it overflowed the page, so we can binary-search for the largest
   font size that still fits on one page.

Requirements: Python 3.8+, and a LaTeX install providing pdflatex with the
packages lmodern, geometry, xcolor, tikz, tcolorbox, enumitem, nicefrac,
amssymb, graphicx (all included in TeX Live / MacTeX / MiKTeX).

Use it from Python (see main.py):
    from recipe_pdf import make_recipe_pdf
    result = make_recipe_pdf("fried_chicken.json", image="photo.jpg")
    print(result.output)

Or from the command line:
    python recipe_pdf.py fried_chicken.json
    python recipe_pdf.py fried_chicken.json --image photo.jpg      # top-right photo
    python recipe_pdf.py fried_chicken.json --explain              # show how each
                                                                   # ingredient was sorted
    python recipe_pdf.py fried_chicken.json --tex-only             # just write the .tex
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from categorize import DEFAULT_FILE, OTHER, Categorizer

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".pdf"}   # what pdflatex can embed

# --------------------------------------------------------------------------
# 1. LaTeX template
#
# Placeholders look like <<NAME>> so they can't clash with LaTeX's own braces
# and backslashes. They are filled in with plain str.replace().
# --------------------------------------------------------------------------

TEMPLATE = r"""
\documentclass{article}

\usepackage[<<PAPER>>, margin=0.5in]{geometry}
\usepackage[T1]{fontenc}
\usepackage[utf8]{inputenc}
\usepackage{textcomp}
\usepackage{lmodern}
\renewcommand{\familydefault}{\sfdefault}   % sans-serif body text
\usepackage{amssymb}                        % \square for checkboxes
\usepackage{nicefrac}                       % 1/2 -> small stacked fraction
\usepackage{graphicx}
\usepackage{xcolor}
\usepackage{tikz}
\usepackage{enumitem}
\usepackage{tcolorbox}

\definecolor{accent}{HTML}{<<ACCENT>>}
\pagestyle{empty}
\setlength{\parindent}{0pt}

% Widths of the two time columns at the right of the recipe (set below, 0 if unused)
\newlength{\durw}   \newlength{\elapw}
\newlength{\numw}   % durw + elapw: the space reserved at the right of the steps
\newlength{\stepsw} % width of the step text itself
\newcommand{\colhead}{\fontsize{<<SMALL>>}{<<SMALL_LEAD>>}\selectfont\bfseries\color{accent}}

% ---- layout dimensions (all relative to the current font size, so they
% ---- scale when the program shrinks the font to fit the page) -------------
\newcommand{\stepindent}{2.1em}
% label sits at \stepindent (under the step text); item text starts 1.1em later
% rightmargin=\numw keeps bullet text out of the Duration/Elapsed columns
\setlist[itemize]{leftmargin=3.2em, rightmargin=\numw, labelwidth=1.1em,
                  labelsep=0pt, align=left, nosep, itemsep=0.15ex, topsep=0.3ex}

% ---- grocery list -----------------------------------------------------------
% \grocerycategory{Name}   : coloured heading with a rule under it
% \groceryitem{text}       : checkbox + text, wrapped lines hang under the text
% \grocerynote{text}       : small italic line under an item (no checkbox)
\newcommand{\grocerycategory}[1]{%
  \par\vspace{0.9ex}%
  {\bfseries\color{accent}\MakeUppercase{#1}}\par\vspace{-0.6ex}%
  {\color{accent}\rule{\linewidth}{0.5pt}}\par\vspace{0.3ex}}
\newcommand{\groceryitem}[1]{%
  \hangindent=1.4em \hangafter=1
  \makebox[1.4em][l]{$\square$}#1\par\vspace{0.3ex}}
\newcommand{\grocerynote}[1]{%
  \vspace{-0.2ex}{\leftskip=1.4em\itshape\footnotesize #1\par}\vspace{0.3ex}}

% ---- recipe steps -------------------------------------------------------------
\newcommand{\stepnum}[1]{%
  \raisebox{0.15em}{\tikz[baseline=(n.base)]\node[circle, fill=accent, text=white,
        inner sep=0.1em, minimum size=1.5em, font=\bfseries\footnotesize](n){#1};}}
% \recipestep{number}{text}{duration}{elapsed}
% The duration/elapsed cells are zero-width boxes dropped onto the step's first
% line, positioned just past the right edge of the step text. Because they have
% no width they can't disturb line breaking.
\newcommand{\recipestep}[4]{%
  \par\vspace{1.1ex}\hangindent=\stepindent \hangafter=1
  \makebox[0pt][l]{\hspace*{\stepsw}\makebox[\durw][c]{#3}\makebox[\elapw][c]{#4}}%
  \makebox[\stepindent][l]{\stepnum{#1}}#2\par\nopagebreak}

% ---- document body ------------------------------------------------------------
\begin{document}
\fontsize{<<FONT>>}{<<LEADING>>}\selectfont
<<TIMECOLS_SETUP>>

% Set the whole page in a box first so we can measure it.
\newsavebox{\recipebox}
\begin{lrbox}{\recipebox}
\begin{minipage}{\textwidth}

% ---------- header (title block, plus optional photo at the top right) ----------
<<HEADER>>

\vspace{1.2ex}
{\color{accent}\rule{\textwidth}{1.2pt}}
\vspace{1ex}

% ---------- two columns ----------
% \vspace{0pt} at the start of each column gives both a real first line,
% so [t] aligns their tops (otherwise a leading box confuses the alignment).
\begin{minipage}[t]{0.30\textwidth}
  \vspace{0pt}
  \begin{tcolorbox}[colback=accent!7, colframe=accent!7, boxrule=0pt,
                    arc=4pt, left=1.2ex, right=1.2ex, top=0.8ex, bottom=1ex]
    \raggedright
    {\large\bfseries Grocery List}
    <<GROCERIES>>
  \end{tcolorbox}
\end{minipage}%
\hfill
\begin{minipage}[t]{0.66\textwidth}
  \vspace{0pt}
  \setlength{\numw}{\dimexpr\durw+\elapw\relax}
  \setlength{\stepsw}{\dimexpr\linewidth-\numw\relax}
  <<TIMECOLS_HEAD>>{\large\bfseries Recipe}
  % Keep step text out of the Duration/Elapsed columns (bullet lists use \numw too).
  {\rightskip=\numw \relax
   <<STEPS>>
   \par}
  <<NOTE>>
\end{minipage}

\end{minipage}
\end{lrbox}

% Report to Python whether the content fits in the text area.
\newlength{\usedheight}
\setlength{\usedheight}{\dimexpr\ht\recipebox+\dp\recipebox\relax}
\typeout{FIT:USED=\the\usedheight AVAILABLE=\the\textheight}
\ifdim\usedheight>\textheight \typeout{FIT:OVERFLOW}\fi

\noindent\usebox{\recipebox}
\end{document}
"""

# --------------------------------------------------------------------------
# 2. Text -> LaTeX helpers
# --------------------------------------------------------------------------

_LATEX_SPECIALS = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_SPECIALS_RE = re.compile("|".join(re.escape(c) for c in _LATEX_SPECIALS))

# "1 1/2" -> 1\,\nicefrac{1}{2}   and   "1/2" -> \nicefrac{1}{2}
_MIXED_FRACTION_RE = re.compile(r"(?<![\d/])(\d+) (\d+)/(\d+)(?![\d/])")
_FRACTION_RE = re.compile(r"(?<![\d/])(\d+)/(\d+)(?![\d/])")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")


def tex(text: str) -> str:
    """Convert plain recipe text into safe LaTeX.

    Order matters: escape LaTeX's special characters FIRST, then add our own
    LaTeX commands (fractions, bold). Otherwise we'd escape our own commands.
    """
    out = _SPECIALS_RE.sub(lambda m: _LATEX_SPECIALS[m.group(0)], text)
    out = _MIXED_FRACTION_RE.sub(r"\1\\,\\nicefrac{\2}{\3}", out)
    out = _FRACTION_RE.sub(r"\\nicefrac{\1}{\2}", out)
    out = _BOLD_RE.sub(r"\\textbf{\1}", out)  # **bold** -> \textbf{bold}
    return out


# --------------------------------------------------------------------------
# 3. JSON -> grocery groups
# --------------------------------------------------------------------------

class RecipeError(Exception):
    """Raised for problems with the input file."""


def validate(recipe: dict) -> None:
    """Fail early, with a readable message, if the JSON is malformed."""
    for key in ("title", "steps"):
        if key not in recipe:
            raise RecipeError(f"missing required key: '{key}'")
    if "ingredients" not in recipe and "groceries" not in recipe:
        raise RecipeError("need an 'ingredients' list (or manual 'groceries' groups)")
    for i, group in enumerate(recipe.get("groceries", []), 1):
        if "category" not in group or "items" not in group:
            raise RecipeError(f"groceries[{i}] needs 'category' and 'items'")
    for i, step in enumerate(recipe["steps"], 1):
        if "text" not in step:
            raise RecipeError(f"steps[{i}] needs a 'text' field")
        dur = step.get("duration")
        if dur is not None and (isinstance(dur, bool)
                                or not isinstance(dur, (int, float)) or dur < 0):
            raise RecipeError(
                f"steps[{i}] 'duration' must be a number of minutes (e.g. 120), got {dur!r}")


def normalize_items(raw: list) -> list[dict]:
    """Accept either "Milk, 1 c" or {"name": "Milk, 1 c", "note": "...",
    "category": "Dairy"} and return uniform dicts with a 'text' key."""
    items = []
    for entry in raw:
        if isinstance(entry, str):
            items.append({"text": entry})
        elif isinstance(entry, dict) and "name" in entry:
            items.append({"text": entry["name"], "note": entry.get("note"),
                          "category": entry.get("category")})
        else:
            raise RecipeError(f"can't understand ingredient entry: {entry!r}")
    return items


def group_groceries(recipe: dict, categorizer: Categorizer):
    """Sort ingredients into store sections.

    Returns (groups, trace):
      groups - [(category name, [item dicts])] in store order, empty ones dropped
      trace  - [(ingredient text, category, reason)] for --explain / warnings
    """
    buckets: dict[str, list[dict]] = {name: [] for name in categorizer.category_names()}
    buckets[OTHER] = []
    trace = []

    for item in normalize_items(recipe.get("ingredients", [])):
        try:
            if item.get("category"):                       # explicit choice wins
                cat, reason = categorizer.canonical(item["category"]), "set in recipe"
            else:
                cat, reason = categorizer.lookup(item["text"])
        except ValueError as e:
            raise RecipeError(f"ingredient {item['text']!r}: {e}")
        buckets[cat].append(item)
        trace.append((item["text"], cat, reason))

    # Optional hand-made groups are merged in (same name = same section).
    for group in recipe.get("groceries", []):
        try:
            cat = categorizer.canonical(group["category"])
        except ValueError:
            cat = group["category"]                        # allow brand-new sections
        buckets.setdefault(cat, []).extend(normalize_items(group["items"]))

    groups = [(name, items) for name, items in buckets.items() if items]
    equipment = normalize_items(recipe.get("equipment", []))
    if equipment:
        groups.append(("Equipment", equipment))
    return groups, trace


# --------------------------------------------------------------------------
# 4. Snippets -> LaTeX
# --------------------------------------------------------------------------

def resolve_image(image: str | None, base: Path) -> Path | None:
    """Check the image exists and is a format pdflatex can embed."""
    if not image:
        return None
    path = (base / image).resolve()
    if not path.is_file():
        raise RecipeError(f"image not found: {path}")
    if path.suffix.lower() not in IMAGE_EXTENSIONS:
        raise RecipeError(
            f"image type '{path.suffix}' isn't supported; use PNG, JPG or PDF "
            "(convert HEIC/WebP/GIF first).")
    return path


def build_header(recipe: dict, image_path: Path | None) -> str:
    left = [r"{\LARGE\bfseries\color{accent} " + tex(recipe["title"]) + r"}\par"]
    if recipe.get("source"):
        left.append(r"\vspace{0.4ex}{\itshape " + tex(recipe["source"]) + r"}\par")
    meta = [tex(recipe[k]) for k in ("timing", "yield") if recipe.get(k)]
    if meta:
        sep = r"\quad{\color{accent}\textbullet}\quad "
        left.append(r"\vspace{0.4ex}{\bfseries " + sep.join(meta) + r"}\par")
    left_tex = "\n".join(left)

    if image_path is None:
        return left_tex

    # Title block on the left, framed photo flush with the top-right corner.
    # The photo has a fixed physical size (it does NOT shrink with the font):
    # at most 30% of the page width and 1.4 inches tall, aspect ratio kept.
    return (
        r"\begin{minipage}[t]{0.67\textwidth}\vspace{0pt}" "\n" + left_tex + "\n"
        r"\end{minipage}\hfill" "\n"
        r"\begin{minipage}[t]{0.31\textwidth}\vspace{0pt}\raggedleft" "\n"
        r"\setlength{\fboxsep}{0pt}\setlength{\fboxrule}{0.8pt}" "\n"
        r"\fcolorbox{accent}{white}{\includegraphics[width=\linewidth,height=1.4in,"
        r"keepaspectratio]{" + image_path.as_posix() + "}}\n"
        r"\end{minipage}"
    )


def build_groceries(groups) -> str:
    parts = []
    for category, items in groups:
        parts.append(r"\grocerycategory{" + tex(category) + "}")
        for item in items:
            parts.append(r"\groceryitem{" + tex(item["text"]) + "}")
            if item.get("note"):
                parts.append(r"\grocerynote{" + tex(item["note"]) + "}")
    return "\n".join(parts)


def format_duration(minutes: float) -> str:
    """Minutes as written in the recipe: 120 -> '120', 7.5 -> '7.5'."""
    return f"{minutes:g}"


def format_elapsed(minutes: float) -> str:
    """Total minutes as H:MM: 120 -> '2:00', 245 -> '4:05'."""
    total = int(round(minutes))
    return f"{total // 60}:{total % 60:02d}"


def has_times(recipe: dict) -> bool:
    """The Duration/Elapsed columns only appear if some step has a duration."""
    return any(step.get("duration") is not None for step in recipe["steps"])


def build_time_columns(recipe: dict) -> tuple[str, str]:
    """Return (setup, heading) LaTeX for the Duration/Elapsed columns."""
    if not has_times(recipe):
        return r"\setlength{\durw}{0pt}\setlength{\elapw}{0pt}", ""
    # Each column is as wide as its heading plus a little breathing room.
    setup = (r"\settowidth{\durw}{\colhead Duration}\addtolength{\durw}{1.2em}" "\n"
             r"\settowidth{\elapw}{\colhead Elapsed}\addtolength{\elapw}{1.2em}")
    heading = (r"\makebox[0pt][l]{\hspace*{\stepsw}"
               r"\makebox[\durw][c]{\colhead Duration}"
               r"\makebox[\elapw][c]{\colhead Elapsed}}")
    return setup, heading


def build_steps(recipe: dict) -> str:
    parts = []
    show_times = has_times(recipe)
    elapsed = 0.0                       # running total, in minutes
    for n, step in enumerate(recipe["steps"], 1):
        duration = step.get("duration")
        if duration is not None:
            elapsed += duration
        dur_tex = format_duration(duration) if duration is not None else ""
        # Elapsed is shown on every step so you can see where you are in the recipe.
        elap_tex = r"\textcolor{accent}{%s}" % format_elapsed(elapsed) if show_times else ""
        parts.append(r"\recipestep{%d}{%s}{%s}{%s}" % (n, tex(step["text"]), dur_tex, elap_tex))
        # Ingredients get a bullet; sub-steps get an en-dash.
        for key, label in (("ingredients", r"\textbullet"),
                           ("substeps", r"\textendash")):
            items = step.get(key)
            if items:
                parts.append(r"\begin{itemize}[label=" + label + "]")
                parts.extend(r"\item " + tex(item) for item in items)
                parts.append(r"\end{itemize}")
    return "\n".join(parts)


def build_note(recipe: dict) -> str:
    note = recipe.get("note")
    if not note:
        return ""
    title = tex(note.get("title", "Note"))
    return (
        r"\par\vspace{2ex}" "\n"
        r"\begin{tcolorbox}[colback=white, colframe=accent, boxrule=0.6pt, "
        r"arc=4pt, left=1.2ex, right=1.2ex, top=0.8ex, bottom=0.8ex, "
        r"title={" + title + r"}, fonttitle=\bfseries, coltitle=white, "
        r"colbacktitle=accent]" "\n"
        + tex(note.get("text", "")) + "\n"
        r"\end{tcolorbox}"
    )


def build_tex(recipe: dict, groups, image_path: Path | None, font_pt: float,
              paper: str, accent: str) -> str:
    """Assemble the final .tex source for a given font size."""
    time_setup, time_head = build_time_columns(recipe)
    replacements = {
        "<<PAPER>>": f"{paper}paper",
        "<<SMALL>>": f"{font_pt * 0.8:.2f}",
        "<<SMALL_LEAD>>": f"{font_pt:.2f}",
        "<<TIMECOLS_SETUP>>": time_setup,
        "<<TIMECOLS_HEAD>>": time_head,
        "<<ACCENT>>": accent.lstrip("#").upper(),
        "<<FONT>>": f"{font_pt:g}",
        "<<LEADING>>": f"{font_pt * 1.25:.2f}",
        "<<HEADER>>": build_header(recipe, image_path),
        "<<GROCERIES>>": build_groceries(groups),
        "<<STEPS>>": build_steps(recipe),
        "<<NOTE>>": build_note(recipe),
    }
    source = TEMPLATE
    for placeholder, value in replacements.items():
        source = source.replace(placeholder, value)
    return source


# --------------------------------------------------------------------------
# 5. Compile + fit to one page
# --------------------------------------------------------------------------

def compile_tex(source: str, workdir: Path) -> tuple[bytes | None, bool, str]:
    """Run pdflatex once. Returns (pdf_bytes, overflowed, log_text)."""
    tex_file = workdir / "recipe.tex"
    tex_file.write_text(source, encoding="utf-8")
    proc = subprocess.run(
        ["pdflatex", "-interaction=nonstopmode", "-halt-on-error",
         "-output-directory", str(workdir), str(tex_file)],
        capture_output=True, text=True, cwd=workdir,
    )
    log_file = workdir / "recipe.log"
    log = log_file.read_text(encoding="utf-8", errors="replace") \
        if log_file.exists() else proc.stdout
    pdf_file = workdir / "recipe.pdf"
    if proc.returncode != 0 or not pdf_file.exists():
        return None, False, log
    return pdf_file.read_bytes(), "FIT:OVERFLOW" in log, log


def summarize_latex_error(log: str) -> str:
    """Pull the useful lines ('! ...' errors) out of a long LaTeX log."""
    lines = log.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("!"):
            return "\n".join(lines[i:i + 6])
    return "\n".join(lines[-15:])


def fit_to_one_page(recipe, groups, image_path, paper, accent,
                    min_pt, max_pt, step_pt, workdir: Path):
    """Binary-search the largest font size whose content fits on one page.

    Bigger font -> taller content, so 'fits' is monotonic in font size, which
    is exactly what binary search needs. Returns (pdf_bytes, tex_source, size).
    """
    n = int(round((max_pt - min_pt) / step_pt))
    sizes = [round(min_pt + i * step_pt, 4) for i in range(n + 1)]
    lo, hi, best = 0, len(sizes) - 1, None

    while lo <= hi:
        mid = (lo + hi) // 2
        source = build_tex(recipe, groups, image_path, sizes[mid], paper, accent)
        pdf, overflow, log = compile_tex(source, workdir)
        if pdf is None:
            raise RecipeError("LaTeX failed to compile:\n" + summarize_latex_error(log))
        if overflow:
            hi = mid - 1
        else:
            best = (pdf, source, sizes[mid])
            lo = mid + 1

    if best is None:
        raise RecipeError(
            f"Recipe doesn't fit on one page even at {min_pt} pt. "
            "Shorten the text or lower --min-font.")
    return best


# --------------------------------------------------------------------------
# 6. Command line
# --------------------------------------------------------------------------

def load_categorizer(recipe: dict, categories_file: Path | None) -> Categorizer:
    """Default keywords, plus (optionally) your own file, plus per-recipe tweaks."""
    categorizer = Categorizer.from_file(DEFAULT_FILE)
    try:
        if categories_file:
            extra = json.loads(Path(categories_file).read_text(encoding="utf-8"))
            categorizer.add_keywords(extra.get("categories", extra), allow_new=True)
        # "category_overrides": {"liquid smoke": "Boxes and Cans"}
        overrides: dict[str, list[str]] = {}
        for keyword, cat in recipe.get("category_overrides", {}).items():
            overrides.setdefault(categorizer.canonical(cat), []).append(keyword)
        categorizer.add_keywords(overrides)
    except (OSError, json.JSONDecodeError, ValueError) as e:
        raise RecipeError(f"problem with category settings: {e}")
    return categorizer


# --------------------------------------------------------------------------
# 7. The function you call from Python
# --------------------------------------------------------------------------

@dataclass
class RecipeResult:
    """What make_recipe_pdf() hands back."""
    output: Path                  # the PDF written (or the .tex file if tex_only=True)
    font_pt: float | None         # font size that fit the page (None if tex_only)
    trace: list = field(default_factory=list)    # (ingredient, category, reason) tuples
    unknown: list = field(default_factory=list)  # ingredients filed under "Other"


def make_recipe_pdf(
    recipe: dict | str | Path,
    output: str | Path | None = None,
    *,
    image: str | Path | None = None,
    categories_file: str | Path | None = None,
    explain: bool = False,
    paper: str = "letter",
    accent: str = "#B5451B",
    max_font: float = 11.0,
    min_font: float = 6.5,
    tex_only: bool = False,
    keep_tex: bool = False,
    base_dir: str | Path | None = None,
    quiet: bool = False,
) -> RecipeResult:
    """Turn a recipe into a one-page PDF.

    recipe          path to a recipe JSON file, OR an already-loaded dict
    output          where to write the PDF. Default: next to the JSON file
                    (required when `recipe` is a dict)
    image           photo for the top-right corner (overrides recipe["image"])
    categories_file extra keyword file, same format as ingredient_categories.json
    explain         print which store section each ingredient went into
    paper           "letter" or "a4"
    accent          accent colour, hex like "#B5451B"
    max_font/min_font  font-size search range in pt
    tex_only        write the .tex source instead of compiling a PDF
    keep_tex        also save the final .tex next to the PDF
    base_dir        folder that the recipe's "image" path is relative to
                    (default: the JSON file's folder, or the current folder
                    when `recipe` is a dict)
    quiet           suppress warnings printed to the terminal

    Raises RecipeError for any problem with the input or the LaTeX build.
    """
    # ---- load ---------------------------------------------------------------
    if isinstance(recipe, (str, Path)):
        json_path = Path(recipe)
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise RecipeError(f"can't read {json_path}: {e}")
        base = Path(base_dir) if base_dir else json_path.parent
        out_pdf = Path(output) if output else json_path.with_suffix(".pdf")
    else:
        data = recipe
        if output is None:
            raise RecipeError("'output' is required when the recipe is passed as a dict")
        base = Path(base_dir) if base_dir else Path.cwd()
        out_pdf = Path(output)

    if not isinstance(data, dict):
        raise RecipeError("a recipe must be a JSON object")
    validate(data)

    # ---- sort ingredients, resolve image ------------------------------------
    categorizer = load_categorizer(data, Path(categories_file) if categories_file else None)
    groups, trace = group_groceries(data, categorizer)
    unknown = [t for t, c, _ in trace if c == OTHER]

    if image:                        # a path you pass in is relative to where you run
        image_path = resolve_image(str(image), Path.cwd())
    else:                            # the JSON's own path is relative to the JSON file
        image_path = resolve_image(data.get("image"), base)

    if explain:
        width = max((len(t) for t, _, _ in trace), default=0)
        for text, cat, reason in trace:
            print(f"  {text:<{width}}  ->  {cat:<15} ({reason})")
    if unknown and not quiet:
        print(f"Warning: {len(unknown)} ingredient(s) not recognized, filed under "
              f"'{OTHER}': {'; '.join(unknown)}\n"
              "  Fix: add a keyword to ingredient_categories.json, or add\n"
              '  "category_overrides": {"keyword": "Category"} to the recipe, or give\n'
              '  the item a category: {"name": "...", "category": "Dairy"}.',
              file=sys.stderr)

    # ---- build ----------------------------------------------------------------
    out_pdf.parent.mkdir(parents=True, exist_ok=True)

    if tex_only:
        source = build_tex(data, groups, image_path, max_font, paper, accent)
        out_tex = out_pdf.with_suffix(".tex")
        out_tex.write_text(source, encoding="utf-8")
        return RecipeResult(out_tex, None, trace, unknown)

    if shutil.which("pdflatex") is None:
        raise RecipeError("pdflatex not found. Install TeX Live, MacTeX or MiKTeX.")

    with tempfile.TemporaryDirectory() as tmp:
        pdf, source, size = fit_to_one_page(
            data, groups, image_path, paper, accent, min_font, max_font, 0.25, Path(tmp))

    out_pdf.write_bytes(pdf)
    if keep_tex:
        out_pdf.with_suffix(".tex").write_text(source, encoding="utf-8")
    return RecipeResult(out_pdf, size, trace, unknown)


# --------------------------------------------------------------------------
# 8. Command line (a thin wrapper around make_recipe_pdf)
# --------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Recipe JSON -> one-page PDF via LaTeX")
    ap.add_argument("json_file", type=Path)
    ap.add_argument("-o", "--output", type=Path,
                    help="output PDF (default: next to the JSON file)")
    ap.add_argument("--image", type=Path,
                    help="photo for the top-right corner (overrides 'image' in the JSON)")
    ap.add_argument("--categories", type=Path,
                    help="extra keyword file, same format as ingredient_categories.json")
    ap.add_argument("--explain", action="store_true",
                    help="print which store section each ingredient was sorted into, and why")
    ap.add_argument("--paper", choices=["letter", "a4"], default="letter")
    ap.add_argument("--accent", default="#B5451B",
                    help="accent colour as hex (default: %(default)s)")
    ap.add_argument("--max-font", type=float, default=11.0,
                    help="largest font size to try, in pt (default: %(default)s)")
    ap.add_argument("--min-font", type=float, default=6.5,
                    help="smallest font size allowed, in pt (default: %(default)s)")
    ap.add_argument("--tex-only", action="store_true",
                    help="write the .tex file at --max-font and skip compiling")
    ap.add_argument("--keep-tex", action="store_true",
                    help="also save the final .tex file next to the PDF")
    args = ap.parse_args(argv)

    try:
        result = make_recipe_pdf(
            args.json_file, args.output, image=args.image,
            categories_file=args.categories, explain=args.explain,
            paper=args.paper, accent=args.accent,
            max_font=args.max_font, min_font=args.min_font,
            tex_only=args.tex_only, keep_tex=args.keep_tex)
    except RecipeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    if result.font_pt is None:
        print(f"Wrote {result.output}")
    else:
        print(f"Wrote {result.output} (font size {result.font_pt:g} pt)")
    return 0


if __name__ == "__main__":
    sys.exit(main())