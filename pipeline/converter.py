import re
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import unquote

from bs4 import BeautifulSoup, Comment
from markdownify import MarkdownConverter


NOISE_SELECTOR = (
    "script, style, nav, [role='navigation'], "
    ".advertisement, .advertisements, [data-ad-slot], "
    ".tracking-pixel, [data-tracking-pixel], "
    ".article-comments, #article-comments, [data-article-comments]"
)


def clean_html(html: str) -> BeautifulSoup:
    """Remove page furniture while keeping article markup and link targets."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in reversed(soup.select(NOISE_SELECTOR)):
        tag.decompose()
    for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
        comment.extract()
    for image in soup.select("img[width='1'][height='1']"):
        if not image.get("alt", "").strip():
            image.decompose()
    for line_break in soup.select("pre br"):
        line_break.replace_with("\n")

    fragments = {unquote(link["href"][1:]) for link in soup.select("a[href^='#']")}
    for target in soup.select("[id], a[name]"):
        for fragment in (target.get("id"), target.get("name")):
            if fragment and fragment in fragments:
                marker = soup.new_tag("zendeskanchor", attrs={"id": fragment})
                target.insert_before(marker)
                fragments.remove(fragment)
    return soup


class ArticleMarkdownConverter(MarkdownConverter):
    def convert_zendeskanchor(self, el, text, parent_tags):
        # Markdown has no portable syntax for retaining a custom fragment ID.
        return f'<a id="{escape(el["id"], quote=True)}"></a>'

    def convert_pre(self, el, text, parent_tags):
        code = el.get_text().replace("\r\n", "\n").replace("\r", "\n")
        if not code.strip():
            return ""
        longest_run = max((len(run) for run in re.findall(r"`+", code)), default=0)
        fence = "`" * max(3, longest_run + 1)
        closing_break = "" if code.endswith("\n") else "\n"
        return f"\n\n{fence}\n{code}{closing_break}{fence}\n\n"

    def convert_td(self, el, text, parent_tags):
        # GFM uses a pipe inside a row as a column delimiter, even inside code spans.
        text = re.sub(r"(?<!\\)\|", lambda _: r"\|", text)
        return super().convert_td(el, text, parent_tags)

    convert_th = convert_td


def article_to_markdown(article: dict) -> str:
    """Render one article using stable metadata order and LF line endings."""
    for field in ("title", "html_url", "updated_at", "body"):
        value = article.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Missing or empty article field: {field}")

    converter = ArticleMarkdownConverter(
        heading_style="ATX",
        bullets="-",
        autolinks=False,
        keep_inline_images_in=["a", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th"],
    )
    body = converter.convert_soup(clean_html(article["body"])).strip()
    if not body:
        raise ValueError("Article has no Markdown content after cleaning.")

    title = " ".join(article["title"].split())
    return (
        f"# {title}\n\n"
        f"Article ID: {article['id']}\n\n"
        f"Article URL: {article['html_url']}\n\n"
        f"Updated At: {article['updated_at']}\n\n"
        f"{body}\n"
    )


def save_article(article: dict, output_dir: Path) -> Path:
    """Save via a temporary sibling so a failed write leaves the old file intact."""
    article_id = article.get("id")
    if type(article_id) is not int or article_id <= 0:
        raise ValueError("Article ID must be a positive integer.")

    markdown = article_to_markdown(article)
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"article-{article_id}.md"
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=output_dir, delete=False
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(markdown)
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return path
