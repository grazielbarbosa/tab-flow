import pytest

from app.api.routes import canonicalize_url, extract_video_id


VALID_ID = "dQw4w9WgXcQ"


def test_extract_video_id_accepts_supported_youtube_urls():
    assert extract_video_id(f"https://www.youtube.com/watch?v={VALID_ID}") == VALID_ID
    assert extract_video_id(f"https://youtu.be/{VALID_ID}") == VALID_ID


@pytest.mark.parametrize(
    "url",
    [
        f"http://youtube.com/watch?v={VALID_ID}",
        f"https://youtube.com/watch?v=../../{VALID_ID}",
        "https://example.com/watch?v=dQw4w9WgXcQ",
        "https://youtu.be/short-id",
    ],
)
def test_extract_video_id_rejects_unsafe_urls(url):
    with pytest.raises(Exception):
        extract_video_id(url)


def test_canonicalize_url_removes_tracking_parameters():
    assert canonicalize_url(f"https://youtu.be/{VALID_ID}?si=tracking", VALID_ID) == f"https://www.youtube.com/watch?v={VALID_ID}"