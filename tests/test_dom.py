from app.sources.dom import parse_html

DOC = """
<div id="main" class="a b">
  <p class="x" data-hook="one">Hello <b>big</b><br>world</p>
  <img src="i.jpg" data-hook="img">
  <p data-hook="two-part">Second</p>
  <script>var x = "<p data-hook='one'>fake</p>";</script>
  <ul><li class="a-last"><a href="/n">Next</a></li></ul>
</div>
"""


def test_select_by_attribute_id_class_and_tag() -> None:
    root = parse_html(DOC)
    assert [n.attrs.get("data-hook") for n in root.select('[data-hook="one"]')] == ["one"]
    assert root.select_one("#main") is not None
    assert root.select_one("div.a.b") is not None
    assert root.select_one("div.c") is None
    assert len(root.select("p")) == 2


def test_attribute_operators_and_presence() -> None:
    root = parse_html(DOC)
    assert [n.text() for n in root.select('[data-hook^="two"]')] == ["Second"]
    assert [n.text() for n in root.select('[data-hook*="part"]')] == ["Second"]
    assert len(root.select("img[src]")) == 1


def test_selector_groups_keep_document_order_without_duplicates() -> None:
    root = parse_html(DOC)
    found = root.select('[data-hook="two-part"], p.x, p')
    assert [n.text() for n in found] == ["Hello big\nworld", "Second"]


def test_descendant_combinator() -> None:
    root = parse_html(DOC)
    assert [n.attrs["href"] for n in root.select("li.a-last a")] == ["/n"]
    assert root.select("p a") == []


def test_text_skips_scripts_and_selected_nodes() -> None:
    root = parse_html(DOC)
    paragraph = root.select_one("p.x")
    assert paragraph is not None
    assert paragraph.text() == "Hello big\nworld"
    assert paragraph.text(skip="b") == "Hello\nworld"
    assert "fake" not in root.text()


def test_void_elements_and_unclosed_tags_do_not_swallow_siblings() -> None:
    root = parse_html('<div><img src="a"><span>one</span><p>two<p>three</div><i>four</i>')
    assert root.select_one("img") is not None
    assert [n.text() for n in root.select("span")] == ["one"]
    assert root.select_one("i") is not None
    assert root.select_one("i").text() == "four"  # type: ignore[union-attr]
