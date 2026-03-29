#!/usr/bin/env python3
"""
119 Address Field Extractor & Normalizer

Extracts, normalizes, and validates Korean addresses from:
  - STT transcription output (신고전화/무전)
  - 출동내역 텍스트 records (10년치)

Builds an address trie from historical dispatch data for:
  - Real-time STT correction ("삼섬동" → "삼성동")
  - Confidence boosting for known addresses
  - Fuzzy matching against canonical address DB

Usage:
    # Build address DB from dispatch history
    python address_field.py build --input dispatch_records.csv

    # Extract address from STT text
    python address_field.py extract "여기 강남구 삼성동 123번지 XX아파트 203호에요"

    # Correct STT errors using address DB
    python address_field.py correct "강남구 삼섬동 XX아파트"

    # Batch process dispatch records
    python address_field.py batch --input records.csv --output enriched.csv
"""

import json
import os
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import List, Optional, Tuple, Dict

# ---------------------------------------------------------------------------
# Address Data Model
# ---------------------------------------------------------------------------

@dataclass
class Address:
    """Structured Korean address."""
    raw: str                              # 원본 텍스트
    sido: str = ""                        # 시/도 (서울특별시)
    sigungu: str = ""                     # 시/군/구 (강남구)
    eupmyeondong: str = ""                # 읍/면/동 (삼성동)
    ri: str = ""                          # 리
    road: str = ""                        # 도로명 (테헤란로)
    building_number: str = ""             # 건물번호 (123)
    building_name: str = ""               # 건물명 (XX아파트)
    dong: str = ""                        # 동 (103동)
    ho: str = ""                          # 호 (203호)
    floor: str = ""                       # 층 (3층)
    detail: str = ""                      # 상세 (앞 주차장)
    jibun: str = ""                       # 지번 (123-4)
    latitude: float = 0.0                 # 위도
    longitude: float = 0.0               # 경도
    confidence: float = 0.0              # 주소 인식 신뢰도 (0~1)
    source: str = ""                      # "stt" | "dispatch" | "corrected"
    corrections: List[str] = field(default_factory=list)  # 교정 이력

    @property
    def full_address(self) -> str:
        """정규화된 전체 주소."""
        parts = [self.sido, self.sigungu, self.eupmyeondong]
        if self.road:
            parts.append(self.road)
        if self.building_number:
            parts.append(self.building_number)
        elif self.jibun:
            parts.append(self.jibun)
        if self.building_name:
            parts.append(self.building_name)
        if self.dong:
            parts.append(self.dong)
        if self.ho:
            parts.append(self.ho)
        if self.floor:
            parts.append(self.floor)
        if self.detail:
            parts.append(self.detail)
        return " ".join(p for p in parts if p)


# ---------------------------------------------------------------------------
# Korean Address Patterns
# ---------------------------------------------------------------------------

# 시/도
SIDO_PATTERNS = [
    "서울", "서울특별시", "서울시",
    "부산", "부산광역시", "부산시",
    "대구", "대구광역시", "대구시",
    "인천", "인천광역시", "인천시",
    "광주", "광주광역시", "광주시",
    "대전", "대전광역시", "대전시",
    "울산", "울산광역시", "울산시",
    "세종", "세종특별자치시", "세종시",
    "경기", "경기도",
    "강원", "강원특별자치도", "강원도",
    "충북", "충청북도", "충남", "충청남도",
    "전북", "전북특별자치도", "전라북도",
    "전남", "전라남도",
    "경북", "경상북도", "경남", "경상남도",
    "제주", "제주특별자치도", "제주도",
]

# 시/도 정규화 매핑
SIDO_NORMALIZE = {
    "서울": "서울특별시", "서울시": "서울특별시",
    "부산": "부산광역시", "부산시": "부산광역시",
    "대구": "대구광역시", "대구시": "대구광역시",
    "인천": "인천광역시", "인천시": "인천광역시",
    "광주": "광주광역시", "광주시": "광주광역시",
    "대전": "대전광역시", "대전시": "대전광역시",
    "울산": "울산광역시", "울산시": "울산광역시",
    "세종": "세종특별자치시", "세종시": "세종특별자치시",
    "경기": "경기도", "강원": "강원특별자치도", "강원도": "강원특별자치도",
    "충북": "충청북도", "충남": "충청남도",
    "전북": "전북특별자치도", "전라북도": "전북특별자치도",
    "전남": "전라남도",
    "경북": "경상북도", "경남": "경상남도",
    "제주": "제주특별자치도", "제주도": "제주특별자치도",
}

# Regex patterns for address components
RE_SIGUNGU = re.compile(r'([가-힣]{1,5}(?:시|군|구))')
RE_DONG = re.compile(r'([가-힣]{1,10}(?:읍|면|동|가|리))')
RE_ROAD = re.compile(r'([가-힣]{1,15}(?:로|길|대로))\s*(\d+(?:-\d+)?)?')
RE_JIBUN = re.compile(r'(\d+(?:-\d+)?)\s*번지?')
RE_BUILDING = re.compile(r'([가-힣a-zA-Z0-9]{1,20}(?:아파트|빌딩|오피스텔|빌라|맨션|타워|센터|병원|학교|마트|상가|공원))')
RE_DONG_HO = re.compile(r'(\d+)\s*동')
RE_HO = re.compile(r'(\d+)\s*호')
RE_FLOOR = re.compile(r'(?:지하\s*)?(\d+|지하\s*\d+)\s*층')
RE_APT_COMPLEX = re.compile(r'([가-힣]{1,10}(?:아파트|APT))\s*(\d+)\s*동\s*(\d+)\s*호')


# ---------------------------------------------------------------------------
# Address Trie (for fast prefix matching & correction)
# ---------------------------------------------------------------------------

class AddressTrie:
    """Trie for fast address component lookup and fuzzy matching."""

    def __init__(self):
        self.children: Dict[str, 'AddressTrie'] = {}
        self.is_end: bool = False
        self.count: int = 0          # 출동 빈도
        self.canonical: str = ""     # 정규화된 이름
        self.metadata: dict = {}

    def insert(self, word: str, canonical: str = "", count: int = 1):
        """Insert a word into the trie."""
        node = self
        for char in word:
            if char not in node.children:
                node.children[char] = AddressTrie()
            node = node.children[char]
        node.is_end = True
        node.count += count
        node.canonical = canonical or word

    def search(self, word: str) -> Optional[Tuple[str, int]]:
        """Exact search. Returns (canonical, count) or None."""
        node = self
        for char in word:
            if char not in node.children:
                return None
            node = node.children[char]
        if node.is_end:
            return (node.canonical, node.count)
        return None

    def fuzzy_search(self, word: str, max_distance: int = 1) -> List[Tuple[str, int, int]]:
        """
        Fuzzy search with edit distance.
        Returns list of (canonical, count, distance) sorted by distance then count.
        """
        results = []
        self._fuzzy_helper(word, 0, self, "", max_distance, results)
        results.sort(key=lambda x: (x[2], -x[1]))
        return results[:5]

    def _fuzzy_helper(self, word: str, idx: int, node: 'AddressTrie',
                      current: str, remaining: int, results: list):
        if remaining < 0:
            return

        if idx == len(word):
            if node.is_end:
                distance = len(word) - len(current) if len(current) != len(word) else 0
                results.append((node.canonical, node.count, abs(distance)))
            # Check for remaining characters in trie (deletion case)
            for char, child in node.children.items():
                if remaining > 0 and child.is_end:
                    results.append((child.canonical, child.count, 1))
            return

        char = word[idx]

        # Exact match
        if char in node.children:
            self._fuzzy_helper(word, idx + 1, node.children[char],
                               current + char, remaining, results)

        # Substitution
        for c, child in node.children.items():
            if c != char:
                self._fuzzy_helper(word, idx + 1, child,
                                   current + c, remaining - 1, results)

        # Deletion (skip character in input)
        self._fuzzy_helper(word, idx + 1, node,
                           current, remaining - 1, results)

        # Insertion (skip character in trie)
        for c, child in node.children.items():
            self._fuzzy_helper(word, idx, child,
                               current + c, remaining - 1, results)

    def prefix_search(self, prefix: str, limit: int = 10) -> List[Tuple[str, int]]:
        """Find all words with given prefix. Returns (canonical, count) list."""
        node = self
        for char in prefix:
            if char not in node.children:
                return []
            node = node.children[char]

        results = []
        self._collect(node, prefix, results, limit)
        results.sort(key=lambda x: -x[1])
        return results[:limit]

    def _collect(self, node: 'AddressTrie', current: str, results: list, limit: int):
        if len(results) >= limit:
            return
        if node.is_end:
            results.append((node.canonical, node.count))
        for char, child in node.children.items():
            self._collect(child, current + char, results, limit)


# ---------------------------------------------------------------------------
# Address Database (built from 10-year dispatch records)
# ---------------------------------------------------------------------------

class AddressDB:
    """Address database built from historical dispatch data."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = Path(db_path) if db_path else self._default_path()
        self.dong_trie = AddressTrie()       # 동/읍/면/리
        self.building_trie = AddressTrie()   # 건물명
        self.road_trie = AddressTrie()       # 도로명
        self.sigungu_trie = AddressTrie()    # 시/군/구
        self.full_address_freq: Dict[str, int] = defaultdict(int)  # 전체 주소 빈도
        self.dong_to_sigungu: Dict[str, str] = {}  # 동 → 구 매핑
        self.building_to_dong: Dict[str, str] = {}  # 건물 → 동 매핑

    def _default_path(self) -> Path:
        hermes_home = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
        return hermes_home / "research" / "119-address-db.json"

    def build_from_records(self, records: List[dict]):
        """
        Build address DB from dispatch records.

        Expected record format:
        {
            "address": "서울특별시 강남구 삼성동 123-4 XX아파트 103동 203호",
            "sido": "서울특별시",   # optional
            "sigungu": "강남구",    # optional
            "dong": "삼성동",       # optional
            ...
        }
        """
        for record in records:
            addr_text = record.get("address", "")
            if not addr_text:
                continue

            self.full_address_freq[addr_text] += 1

            # Extract and index components
            sido = record.get("sido", "")
            sigungu = record.get("sigungu", "")
            dong = record.get("dong", "")
            building = record.get("building_name", "")
            road = record.get("road", "")

            # If structured fields not provided, parse from address text
            if not dong:
                m = RE_DONG.search(addr_text)
                if m:
                    dong = m.group(1)

            if not sigungu:
                m = RE_SIGUNGU.search(addr_text)
                if m:
                    sigungu = m.group(1)

            if not building:
                m = RE_BUILDING.search(addr_text)
                if m:
                    building = m.group(0)

            if not road:
                m = RE_ROAD.search(addr_text)
                if m:
                    road = m.group(1)

            # Index into tries
            if dong:
                self.dong_trie.insert(dong, dong)
                if sigungu:
                    self.dong_to_sigungu[dong] = sigungu

            if building:
                self.building_trie.insert(building, building)
                if dong:
                    self.building_to_dong[building] = dong

            if road:
                self.road_trie.insert(road, road)

            if sigungu:
                self.sigungu_trie.insert(sigungu, sigungu)

        print(f"  Address DB built:")
        print(f"    Unique addresses: {len(self.full_address_freq):,}")
        print(f"    동/읍/면: {self._count_entries(self.dong_trie):,}")
        print(f"    건물명: {self._count_entries(self.building_trie):,}")
        print(f"    도로명: {self._count_entries(self.road_trie):,}")
        print(f"    시/군/구: {self._count_entries(self.sigungu_trie):,}")

    def _count_entries(self, trie: AddressTrie) -> int:
        count = 1 if trie.is_end else 0
        for child in trie.children.values():
            count += self._count_entries(child)
        return count

    def save(self):
        """Save DB to disk."""
        data = {
            "full_address_freq": dict(self.full_address_freq),
            "dong_to_sigungu": self.dong_to_sigungu,
            "building_to_dong": self.building_to_dong,
        }
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.db_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"  Saved: {self.db_path}")

    def load(self) -> bool:
        """Load DB from disk."""
        if not self.db_path.exists():
            return False
        with open(self.db_path, encoding="utf-8") as f:
            data = json.load(f)

        self.full_address_freq = defaultdict(int, data.get("full_address_freq", {}))
        self.dong_to_sigungu = data.get("dong_to_sigungu", {})
        self.building_to_dong = data.get("building_to_dong", {})

        # Rebuild tries from frequency data
        for addr, count in self.full_address_freq.items():
            m = RE_DONG.search(addr)
            if m:
                self.dong_trie.insert(m.group(1), m.group(1), count)
            m = RE_BUILDING.search(addr)
            if m:
                self.building_trie.insert(m.group(0), m.group(0), count)
            m = RE_ROAD.search(addr)
            if m:
                self.road_trie.insert(m.group(1), m.group(1), count)
            m = RE_SIGUNGU.search(addr)
            if m:
                self.sigungu_trie.insert(m.group(1), m.group(1), count)

        print(f"  Loaded: {self.db_path}")
        return True


# ---------------------------------------------------------------------------
# Address Extractor
# ---------------------------------------------------------------------------

class AddressExtractor:
    """Extract structured address from raw Korean text (STT output)."""

    def __init__(self, db: Optional[AddressDB] = None):
        self.db = db or AddressDB()

    def extract(self, text: str) -> Address:
        """Extract address from raw text."""
        addr = Address(raw=text)

        # 1. 시/도 추출
        for sido in SIDO_PATTERNS:
            if sido in text:
                addr.sido = SIDO_NORMALIZE.get(sido, sido)
                break

        # 2. 시/군/구 추출
        m = RE_SIGUNGU.search(text)
        if m:
            addr.sigungu = m.group(1)

        # 3. 동/읍/면 추출
        m = RE_DONG.search(text)
        if m:
            addr.eupmyeondong = m.group(1)
            # 시/도 미확인 시 동 → 구 → 시도 역추적
            if not addr.sigungu and self.db:
                addr.sigungu = self.db.dong_to_sigungu.get(addr.eupmyeondong, "")

        # 4. 아파트 복합 패턴 (XX아파트 103동 203호)
        m = RE_APT_COMPLEX.search(text)
        if m:
            addr.building_name = m.group(1)
            addr.dong = f"{m.group(2)}동"
            addr.ho = f"{m.group(3)}호"
        else:
            # 개별 추출
            m = RE_BUILDING.search(text)
            if m:
                addr.building_name = m.group(0)

            m = RE_DONG_HO.search(text)
            if m:
                addr.dong = f"{m.group(1)}동"

            m = RE_HO.search(text)
            if m:
                addr.ho = f"{m.group(1)}호"

        # 5. 도로명 추출
        m = RE_ROAD.search(text)
        if m:
            addr.road = m.group(1)
            if m.group(2):
                addr.building_number = m.group(2)

        # 6. 지번 추출
        m = RE_JIBUN.search(text)
        if m:
            addr.jibun = m.group(1)

        # 7. 층 추출
        m = RE_FLOOR.search(text)
        if m:
            addr.floor = f"{m.group(1)}층"

        # 8. 신뢰도 산출
        addr.confidence = self._calc_confidence(addr)
        addr.source = "stt"

        return addr

    def _calc_confidence(self, addr: Address) -> float:
        """Calculate address confidence score (0~1)."""
        score = 0.0
        max_score = 0.0

        # 필수 필드 가중치
        weights = {
            "sigungu": 0.25,
            "eupmyeondong": 0.25,
            "road_or_jibun": 0.2,
            "building": 0.15,
            "detail": 0.15,
        }

        if addr.sigungu:
            score += weights["sigungu"]
            # DB에 있으면 보너스
            if self.db and self.db.sigungu_trie.search(addr.sigungu):
                score += 0.05
        max_score += weights["sigungu"]

        if addr.eupmyeondong:
            score += weights["eupmyeondong"]
            if self.db and self.db.dong_trie.search(addr.eupmyeondong):
                score += 0.05
        max_score += weights["eupmyeondong"]

        if addr.road or addr.jibun:
            score += weights["road_or_jibun"]
        max_score += weights["road_or_jibun"]

        if addr.building_name:
            score += weights["building"]
            if self.db and self.db.building_trie.search(addr.building_name):
                score += 0.05
        max_score += weights["building"]

        if addr.dong or addr.ho or addr.floor:
            score += weights["detail"]
        max_score += weights["detail"]

        return min(1.0, score / max_score) if max_score > 0 else 0.0


# ---------------------------------------------------------------------------
# Address Corrector (using AddressDB)
# ---------------------------------------------------------------------------

class AddressCorrector:
    """Correct STT address errors using historical dispatch data."""

    def __init__(self, db: AddressDB):
        self.db = db
        self.extractor = AddressExtractor(db)

    def correct(self, text: str) -> Address:
        """Extract and correct address from STT text."""
        addr = self.extractor.extract(text)
        addr = self._correct_dong(addr)
        addr = self._correct_building(addr)
        addr = self._correct_road(addr)
        addr = self._infer_missing(addr)

        if addr.corrections:
            addr.source = "corrected"
            # Recalculate confidence after corrections
            addr.confidence = self.extractor._calc_confidence(addr)

        return addr

    def _correct_dong(self, addr: Address) -> Address:
        """Correct 동/읍/면 using fuzzy matching."""
        if not addr.eupmyeondong:
            return addr

        exact = self.db.dong_trie.search(addr.eupmyeondong)
        if exact:
            return addr  # Already correct

        # Fuzzy search
        candidates = self.db.dong_trie.fuzzy_search(addr.eupmyeondong, max_distance=1)
        if candidates:
            best = candidates[0]  # (canonical, count, distance)
            old = addr.eupmyeondong
            addr.eupmyeondong = best[0]
            addr.corrections.append(f"동: '{old}' → '{best[0]}' (빈도:{best[1]}, 거리:{best[2]})")

        return addr

    def _correct_building(self, addr: Address) -> Address:
        """Correct building name using fuzzy matching."""
        if not addr.building_name:
            return addr

        exact = self.db.building_trie.search(addr.building_name)
        if exact:
            return addr

        candidates = self.db.building_trie.fuzzy_search(addr.building_name, max_distance=1)
        if candidates:
            best = candidates[0]
            old = addr.building_name
            addr.building_name = best[0]
            addr.corrections.append(f"건물: '{old}' → '{best[0]}' (빈도:{best[1]})")

        return addr

    def _correct_road(self, addr: Address) -> Address:
        """Correct road name using fuzzy matching."""
        if not addr.road:
            return addr

        exact = self.db.road_trie.search(addr.road)
        if exact:
            return addr

        candidates = self.db.road_trie.fuzzy_search(addr.road, max_distance=1)
        if candidates:
            best = candidates[0]
            old = addr.road
            addr.road = best[0]
            addr.corrections.append(f"도로: '{old}' → '{best[0]}' (빈도:{best[1]})")

        return addr

    def _infer_missing(self, addr: Address) -> Address:
        """Infer missing fields from known fields using DB relationships."""
        # 건물명 → 동 추론
        if addr.building_name and not addr.eupmyeondong:
            dong = self.db.building_to_dong.get(addr.building_name)
            if dong:
                addr.eupmyeondong = dong
                addr.corrections.append(f"동 추론: '{addr.building_name}' → '{dong}'")

        # 동 → 구 추론
        if addr.eupmyeondong and not addr.sigungu:
            sigungu = self.db.dong_to_sigungu.get(addr.eupmyeondong)
            if sigungu:
                addr.sigungu = sigungu
                addr.corrections.append(f"구 추론: '{addr.eupmyeondong}' → '{sigungu}'")

        return addr


# ---------------------------------------------------------------------------
# Whisper Integration — Address Bias
# ---------------------------------------------------------------------------

def generate_whisper_hotwords(db: AddressDB, top_n: int = 5000) -> List[str]:
    """
    Generate hotword list for Whisper from address DB.
    These bias the language model toward known addresses.

    Returns list of address components sorted by frequency.
    """
    hotwords = {}

    # Collect all dong names with frequency
    def _collect_from_trie(trie: AddressTrie, prefix: str = ""):
        if trie.is_end:
            hotwords[trie.canonical] = hotwords.get(trie.canonical, 0) + trie.count
        for char, child in trie.children.items():
            _collect_from_trie(child, prefix + char)

    _collect_from_trie(db.dong_trie)
    _collect_from_trie(db.building_trie)
    _collect_from_trie(db.road_trie)
    _collect_from_trie(db.sigungu_trie)

    # Sort by frequency
    sorted_words = sorted(hotwords.items(), key=lambda x: -x[1])
    return [word for word, _ in sorted_words[:top_n]]


def generate_whisper_prompt(addr_context: str = "", db: Optional[AddressDB] = None) -> str:
    """
    Generate Whisper initial_prompt for 119 domain.
    Whisper uses this to bias transcription toward expected vocabulary.
    """
    base_prompt = (
        "119 긴급신고 전화. "
        "신고자가 위치와 상황을 설명합니다. "
        "주소, 증상, 사고유형을 정확히 전사합니다. "
    )

    # Add common 119 terms
    domain_terms = (
        "화재 구급 구조 교통사고 심정지 심폐소생술 "
        "의식없음 호흡곤란 출혈 골절 화상 중독 익수 "
        "추락 감전 질식 발작 뇌졸중 심근경색 "
        "앰뷸런스 구급대 소방서 응급실 "
    )

    # Add top addresses from DB if available
    top_addresses = ""
    if db:
        top_dongs = db.dong_trie.prefix_search("", limit=50)
        if top_dongs:
            dong_names = " ".join(name for name, _ in top_dongs[:30])
            top_addresses = f"주요 지역: {dong_names} "

    return base_prompt + domain_terms + top_addresses + (addr_context or "")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _demo_extract(text: str):
    """Demo: extract address from text."""
    extractor = AddressExtractor()
    addr = extractor.extract(text)
    print(f"\n입력: {text}")
    print(f"추출 결과:")
    print(f"  시/도: {addr.sido}")
    print(f"  시/군/구: {addr.sigungu}")
    print(f"  읍/면/동: {addr.eupmyeondong}")
    print(f"  도로명: {addr.road}")
    print(f"  건물번호: {addr.building_number}")
    print(f"  건물명: {addr.building_name}")
    print(f"  지번: {addr.jibun}")
    print(f"  동: {addr.dong}")
    print(f"  호: {addr.ho}")
    print(f"  층: {addr.floor}")
    print(f"  신뢰도: {addr.confidence:.2f}")
    print(f"  정규화: {addr.full_address}")


def _demo_correct(text: str):
    """Demo: correct address using DB."""
    db = AddressDB()
    if not db.load():
        print("Address DB not found. Run 'build' first.")
        return
    corrector = AddressCorrector(db)
    addr = corrector.correct(text)
    print(f"\n입력: {text}")
    print(f"교정 결과:")
    print(f"  정규화: {addr.full_address}")
    print(f"  신뢰도: {addr.confidence:.2f}")
    if addr.corrections:
        print(f"  교정 내역:")
        for c in addr.corrections:
            print(f"    - {c}")
    else:
        print(f"  교정 없음 (원본 정확)")


def main():
    args = sys.argv[1:]

    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return

    cmd = args[0]

    if cmd == "extract" and len(args) > 1:
        _demo_extract(" ".join(args[1:]))

    elif cmd == "correct" and len(args) > 1:
        _demo_correct(" ".join(args[1:]))

    elif cmd == "demo":
        # Run demo with sample 119 calls
        samples = [
            "여기 강남구 삼성동 123번지 XX아파트 103동 203호에요",
            "서울 영등포구 여의도동 테헤란로 152 XX빌딩 3층이요",
            "부산 해운대구 우동 마린시티 XX아파트 45동 1502호",
            "여기 어디냐면요 경기도 수원시 팔달구 인계동이요 사거리 근처",
            "강남역 3번출구 앞이요 사람이 쓰러졌어요",
            "XX로 한 50미터쯤 가면 GS25 편의점 앞이요",
        ]
        print("=== 119 Address Field Extraction Demo ===\n")
        for s in samples:
            _demo_extract(s)
            print()

    elif cmd == "whisper-prompt":
        db = AddressDB()
        db.load()
        prompt = generate_whisper_prompt(db=db)
        print(f"Whisper prompt:\n{prompt}")

    elif cmd == "hotwords":
        db = AddressDB()
        if not db.load():
            print("Address DB not found.")
            return
        words = generate_whisper_hotwords(db, top_n=100)
        print(f"Top {len(words)} hotwords:")
        for w in words:
            print(f"  {w}")

    else:
        print(f"Unknown command: {cmd}")
        print("Use: extract, correct, build, batch, demo, whisper-prompt, hotwords")


if __name__ == "__main__":
    main()
