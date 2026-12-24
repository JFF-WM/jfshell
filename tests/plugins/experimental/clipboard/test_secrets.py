"""Tests: which copied texts are passwords, and where one stands in a text."""

import time

import pytest

from src.plugins.experimental.clipboard import _secrets as secrets


@pytest.mark.parametrize(
    "text, name, sure",
    [
        ("Xk9#vQ2!mZp4Lw", secrets.PASSWORD, True),
        ("aK7dP2xQ9mL4vT8z", secrets.PASSWORD, True),
        ("Senha@123", secrets.PASSWORD, False),
        ("P@ssw0rd", secrets.PASSWORD, False),
        ("password123", secrets.PASSWORD, False),
        ("x7#kq2!vm9p", secrets.PASSWORD, False),
        ("vT8wQz1LpN", secrets.PASSWORD, False),
        ("x7kq2vm9pa4", secrets.PASSWORD, False),
        ("k3yb0ard!cat", secrets.PASSWORD, False),
        ("a;K<9}x!2w", secrets.PASSWORD, False),
        ("ghp_abcdefghijklmnopqrstuvwxyz0123", secrets.TOKEN, True),
        ("sk_live_abcdefghijklmnop1234", secrets.TOKEN, True),
        ("4111 1111 1111 1111", None, None),
        ("4539 1488 0343 6467", secrets.CARD, False),
        ("378282246310005", secrets.CARD, False),
        (
            "legal winner thank year wave sausage worth useful orbit hint yellow lamp",
            secrets.PHRASE,
            False,
        ),
        (
            "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaA==\n"
            "-----END OPENSSH PRIVATE KEY-----\n",
            secrets.KEY,
            True,
        ),
    ],
)
def test_a_secret_on_its_own(text, name, sure):
    found = secrets.whole(text)
    assert (found and (found.name, found.sure)) == (name and (name, sure))


@pytest.mark.parametrize(
    "text",
    """iPhone15ProMax README2024 ScreenRecorder2 snake_case_name2 camelCaseName12
    Ubuntu-24.04 v1.2.3-beta1 SM-G991B WH-1000XM5 org.jfshell.Panel2 root@192.168.0.1
    neo@matrix2 lodash@4.17.21 react@18.2.0 @types/node18 #hashtag2024 $HOME_DIR1
    R$1.250,00 10:30-11:45 2024-12-24T09:20:11 x86_64-linux-gnu node18-alpine
    Ctrl+Shift+F12 libgtk4-layer-shell.so.0 fix/issue-1234 B08N5WRWNW LB123456789BR
    0957f42bf2d08a56e391e 550e8400-e29b-41d4-a716-446655440000 getValue2(x) foo(bar1)
    me.Name1@example.com https://a.b/Xk9#vQ2!mZp4Lw /home/neo/x1!y **bold123**
    %20foo%2Fbar1 ~/Git/jfshell2 1798107103593000 5511987654321 clip_1734934.png
    std::vec2 a->b2c3d4 width=1920 kubernetes hunter2""".split(),
)
def test_everyday_words_are_none(text):
    assert secrets.whole(text) is None


def test_sentences_and_lists_are_none():
    assert secrets.whole("Hello World 123!") is None
    assert secrets.whole("please send me the file that you made for our small team") is None
    assert secrets.whole("one two three four five six seven eight nine ten") is None


def _hidden(text):
    return secrets.masked(text, secrets.spans(text)).replace(secrets.MASK, "*")


@pytest.mark.parametrize(
    "text, shown",
    [
        ("DB_HOST=localhost\nDB_PASSWORD=hunter\nPORT=80", "DB_HOST=localhost\nDB_PASSWORD=*\nPORT=80"),
        ('password = "abacate"', 'password = "*"'),
        ("{'client_secret': 'a1b2c3d4e5'}", "{'client_secret': '*'}"),
        ("Wi-Fi password: Casa2024!", "Wi-Fi password: *"),
        ("a senha do wifi: casa1234.", "a senha do wifi: *"),
        ("postgres://neo:s3cret@db.local/app", "postgres://neo:*@db.local/app"),
        ("Authorization: Bearer abc123def456ghi", "Authorization: Bearer *"),
        ("https://a.b/x?id=5&access_token=a1b2c3d4e5f6g7", "https://a.b/x?id=5&access_token=*"),
        ("mysql --password=hunter2 -u root", "mysql --password=* -u root"),
        ("curl -u neo:hunter2 https://a.b", "curl -u neo:* https://a.b"),
        ("git clone with ghp_abcdefghijklmnopqrstuvwxyz0123 now", "git clone with * now"),
        ("card 4539 1488 0343 6467 exp 12/29", "card * exp 12/29"),
        ("otpauth://totp/Me?secret=JBSWY3DPEHPK3PXP&issuer=X", "otpauth://totp/Me?secret=*&issuer=X"),
        (
            "key:\n-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\nend",
            "key:\n*\nend",
        ),
    ],
)
def test_only_the_secret_part_is_hidden(text, shown):
    assert _hidden(text) == shown


@pytest.mark.parametrize(
    "text",
    [
        "password = get_password()",
        "password = user.password",
        "password=os.environ['DB_PASSWORD']",
        "PASSWORD=${DB_PASSWORD}",
        "export TOKEN=$OTHER_TOKEN",
        "password: string",
        "def login(user: str, password: str = None):",
        'password: "Enter your password"',
        "max_tokens=4096",
        "tokens: 1500 used",
        "secretName: my-secret",
        "TOKEN_URL=https://a.b/token1",
        "PASSWORD_FILE=/run/secrets/db1",
        "Forgot your password? Click here: https://a.b/reset1",
        "The secret: be kind to people",
        "Basic understanding1 of things",
        "https://a.b/watch?v=dQw4w9WgXcQ&t=10",
        "[link](https://a.b:8080/x@y)",
        "order 1234 5678 9012 3456 shipped",
        "password=<your password>",
        "password: ********",
    ],
)
def test_code_and_sentences_stay_as_they_are(text):
    assert secrets.spans(text) == []


def test_what_a_password_manager_copies():
    app = "org.keepassxc.KeePassXC"
    assert secrets.from_manager("hunter2", app)
    assert not secrets.from_manager("hunter2", "firefox")
    assert not secrets.from_manager("https://a.b", app)
    assert not secrets.from_manager("me@example.com", app)
    assert not secrets.from_manager("a note of mine", app)


def test_a_long_text_is_read_fast():
    begin = time.perf_counter()
    for text in ("password " * 11_000, "a" * 99_000, "token-" * 16_000, "1 " * 49_000):
        secrets.spans(text)
        secrets.whole(text)
    assert time.perf_counter() - begin < 2
