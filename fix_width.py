path = r"C:\Users\Hansol\260609오전\korean_stocks.py"
with open(path, "r", encoding="utf-8") as f:
    content = f.read()
content = content.replace('use_container_width=True', 'width="stretch"')
content = content.replace('use_container_width=False', 'width="content"')
with open(path, "w", encoding="utf-8") as f:
    f.write(content)
print("완료:", content.count('width="stretch"'), "개 치환")
