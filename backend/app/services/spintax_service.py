import re
import random

class SpintaxEngine:
    """
    Recursive Spintax parser supporting nested expressions like:
    {Xin chào|Chào {bạn|anh chị}} {mọi người|cả nhà}!
    Supports UTF-8 Vietnamese text.
    """

    _pattern = re.compile(r"\{([^{}]+)\}")

    @classmethod
    def spin(cls, text: str) -> str:
        if not text:
            return ""

        # Continuously replace inner-most {a|b} until none remain
        while True:
            match = cls._pattern.search(text)
            if not match:
                break
            choices = match.group(1).split("|")
            chosen = random.choice(choices)
            text = text[:match.start()] + chosen + text[match.end():]

        return text.strip()

spintax = SpintaxEngine()

GENERIC_UNIVERSAL_BIO_TEMPLATES = [
    # Theme 1: Lối sống tích cực & Bình yên (Chill & Positive Lifestyle)
    "{Mỗi ngày là một niềm vui|Cứ bình thản mà sống|Góc nhỏ bình yên|Sống chậm lại một chút|Tận hưởng từng khoảnh khắc|Lan tỏa năng lượng tích cực|Chia sẻ những điều tốt đẹp} {✨|🌿|☕|🌻|🕊️|🤍} {Chúc bạn một ngày an yên|Keep smiling|Cùng kết nối nhé} {❤️|🥰|🍀}",

    # Theme 2: Học hỏi, Phát triển & Động lực (Growth & Mindset)
    "{Học hỏi và phát triển mỗi ngày|Tập trung vào chính mình|Cố gắng hơn hôm qua|Kiên trì với mục tiêu|Hành trình vạn dặm bắt đầu từ một bước chân} {🌱|📖|🎯|💡|🔥} {Cùng nhau tiến bộ nhé|Đừng bỏ cuộc|Never give up} {💪|✨|🙌}",

    # Theme 3: Tối giản, Nhẹ nhàng & Aesthetic (Minimalist & Aesthetic)
    "{Simple life, happy mind|Just be yourself|Vạn sự tùy duyên|Ghé qua để lại một nụ cười nha|Lưu giữ những khoảnh khắc đẹp} {🫧|☁️|🤍|🌸|💫} {Welcome to my world|Cảm ơn vì đã ghé thăm} {🌷|✨|🤍}",

    # Theme 4: Hài hước, Đáng yêu & Giải trí đời thường (Humor & Casual)
    "{Ở đây có nhiều điều dễ thương|Xem video vui vẻ không quạu nha|Một chút đáng yêu cho ngày dài|Nụ cười của bạn là niềm vui của mình|Lạc quan giữa đời bận rộn} {😸|😆|☀️|🎈|🎉} {Bấm follow để cùng vui vẻ nhé|Cười lên nào} {🥰|🫶|❤️}",

    # Theme 5: Kết nối bạn bè & Giao lưu (Social Connection)
    "{Chào mừng bạn đến với kênh của mình|Rất vui được làm quen với mọi người|Nơi chia sẻ và kết nối|Cùng theo dõi hành trình này nhé} {👋|✨|🫶|🤝|🌈} {Follow để làm quen nha|Have a nice day!|Chúc bạn vạn dặm bình an} {🌸|🍀|✨}",

    # Theme 6: Cuộc sống thường nhật & Thư giãn (Daily Vibe & Relaxation)
    "{Thư giãn sau những giờ bận rộn|Âm nhạc và những mẩu chuyện nhỏ|Thương mình một chút|Cuộc sống qua lăng kính đời thường} {🎧|☕|🌙|🍃|🕯️} {Ghé chơi cho vui nha|Mong bạn luôn bình an} {🤍|✨|🕊️}"
]


def generate_generic_bio() -> str:
    """
    Sinh tiểu sử (Bio) đa dạng, tự nhiên, không chia theo ngách/niche cụ thể.
    Đảm bảo độ dài an toàn tối đa 80 ký tự theo quy định của TikTok.
    """
    template = random.choice(GENERIC_UNIVERSAL_BIO_TEMPLATES)
    res = spintax.spin(template).strip()
    return res[:80]

