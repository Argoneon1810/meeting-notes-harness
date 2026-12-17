# 뼈대와 내용을 가르는 규칙. 이 폴더의 훅들이 함께 읽는다.
# main: 뼈대만. meetings: main + 회의 내용. 합치는 방향은 main → meetings 하나뿐이다.
CONTENT='^(series/|inbox/|decisions\.md$|\.agents/overrides/|\.agents/hooks\.json$)'
KEEP='^inbox/\.gitkeep$'
SKELETON=main
MEETINGS=meetings

only_content() { grep -E "$CONTENT" | grep -vE "$KEEP"; }
only_skeleton() { grep -vE "$CONTENT" ; }

# 그 커밋의 이력 전체에 있는 회의 자료(처음 다섯 개)
content_in_history() {
  git -c core.quotepath=off log --format= --name-only --root -m "$1" | only_content | sort -u | head -n 5
}

# 내용을 커밋하는 브랜치: meetings와 그 작업 브랜치
for_meetings() { case "$1" in "$MEETINGS" | "$MEETINGS"-work/*) return 0 ;; *) return 1 ;; esac; }

is_zero() { case "$1" in *[!0]*) return 1 ;; *) return 0 ;; esac; }
