"""
main.py - make a recipe PDF by calling recipe_pdf as a function.

Edit the settings below and run:   python main.py

Keep these files in the same folder:
    main.py, recipe_pdf.py, categorize.py, ingredient_categories.json
"""

from recipe_pdf import RecipeError, make_recipe_pdf

# ---------------------------------------------------------------------------
# Settings - change these
# ---------------------------------------------------------------------------
RECIPE_FILE = "fried_chicken.json"      # the recipe to turn into a PDF
OUTPUT_FILE = "fried_chicken.pdf"       # where to save it (None = next to the JSON)
IMAGE_FILE = None                       # e.g. "photo.jpg" for the top-right corner
PAPER = "letter"                        # "letter" or "a4"
ACCENT = "#B5451B"                      # accent colour (hex)
SHOW_CATEGORIES = True                  # print how each ingredient was sorted


def main() -> None:
    try:
        result = make_recipe_pdf(
            RECIPE_FILE,
            OUTPUT_FILE,
            image=IMAGE_FILE,
            paper=PAPER,
            accent=ACCENT,
            explain=SHOW_CATEGORIES,
        )
    except RecipeError as error:
        # Bad JSON, missing image, unknown category, LaTeX failure, etc.
        print(f"Could not make the PDF: {error}")
        return

    print(f"Saved {result.output} (font size {result.font_pt:g} pt)")
    if result.unknown:
        print("These ingredients need a category:", ", ".join(result.unknown))


# ---------------------------------------------------------------------------
# You can also pass the recipe as a Python dict instead of a JSON file:
#
#     make_recipe_pdf(
#         {
#             "title": "Buttered Toast",
#             "yield": "2 slices",
#             "ingredients": ["Bread, 2 slices", "Butter, 2 T", "Salt, 1 pinch"],
#             "steps": [
#                 {"text": "Toast the bread"},
#                 {"text": "Butter it while hot, then sprinkle with salt"},
#             ],
#         },
#         output="toast.pdf",        # required when passing a dict
#     )
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    main()