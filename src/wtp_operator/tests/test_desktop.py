from urllib.parse import urlencode

from wtp_operator.browser.desktop import NEWS_CUE, news_home_result, news_query


def test_spoken_and_typed_news_commands_share_the_same_plan():
    assert news_query(NEWS_CUE) == "we the people news"
    typed = "Open Chrome, search for We The People News, open the site, and scroll down to the latest story."
    assert news_query(typed) == "we the people news"
    assert news_query(typed + " Then submit a form.") is None


def test_search_only_accepts_the_official_homepage():
    destination = "https://www.wtpnews.org/"
    wrapped = "//duckduckgo.com/l/?" + urlencode({"uddg": destination})
    assert news_home_result(wrapped) == destination
    assert news_home_result(destination + "blog/") is None
    assert news_home_result("https://www.wtpnews.org.example/") is None
