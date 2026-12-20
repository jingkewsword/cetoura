"""Regression cases for rule order, window invalidation and cache lifetime."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.lexicon import _parse_line
from app import lexicon


def rules(*lines):
    return lexicon.Lexicon([_parse_line(line) for line in lines])


class LexiconTests(unittest.TestCase):
    def test_only_candidates_reach_regex_and_boundaries_still_apply(self):
        lex = rules("Acme", "C++", "A.B", "Unused")
        with patch.object(lexicon, "_replace_ascii", wraps=lexicon._replace_ascii) as sub:
            self.assertEqual(lex.apply("用acme_acme Xacme acme2 c++ a.b axb"),
                             "用Acme_Acme Xacme acme2 C++ A.B axb")
            self.assertEqual([call.args[1] for call in sub.call_args_list], ["Acme", "C++", "A.B"])

    def test_unicode_ignorecase_and_order(self):
        lex = rules("id", "ID", "SS", "KK", "AA", "Aa")
        self.assertEqual(lex.apply("İd ıd ſs Kk aa AAİ"), "ID ID SS KK Aa AAİ")

    def test_cascade_and_toggle(self):
        lex = rules("时事", "实事", "事实")
        self.assertEqual(lex.apply("实施和实施", True), "事实和事实")
        self.assertEqual(lex.apply("实施", False), "实施")

    def test_replace_shorter_and_longer_then_match_new_neighbor(self):
        lex = rules("鲸围=>露娜", "鲸=>海", "实|lu,na", "Luna|shi shi", "LUNA")
        self.assertEqual(lex.apply("鲸围施，露娜施"), "LUNA，LUNA")

    def test_overlap_when_first_window_already_matches(self):
        # Homophones skip identical text, but explicit readings consume it.
        self.assertEqual(rules("你你").apply("你你拟", True), "你你你")
        self.assertEqual(rules("你你|ni ni").apply("你你拟"), "你你拟")

    def test_polyphonic_phrases(self):
        self.assertEqual(rules("Bank|yin hang", "Walk|xing zou").apply("银行行走"), "BankWalk")

    def test_only_dictionary_terms_are_cached_without_eviction(self):
        lex = rules("鲸尾", "海岸线", "Luna|lu na")
        lex.apply("春光明媚，露娜到达。", True)
        self.assertEqual(set(lex._term_pinyin), {"鲸尾", "海岸线"})

    def test_reload_replaces_cached_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dict.txt"
            path.write_text("事实", encoding="utf-8")
            first = lexicon.Lexicon.load(path)
            self.assertEqual(first.apply("实施", True), "事实")
            path.write_text("时事", encoding="utf-8")
            second = lexicon.Lexicon.load(path)
            self.assertEqual(second.apply("实施", True), "时事")
            self.assertEqual(set(second._term_pinyin), {"时事"})

    def test_repeated_windows_and_ascii_neighbors(self):
        lex = rules("A.B", "Acme", "事实", "Luna|lu na")
        for _ in range(3):
            self.assertEqual(
                lex.apply("露娜露娜实施实施 a.b:a.b 2acme acme2 _acme_ 中acme文", True),
                "LunaLuna事实事实 A.B:A.B 2acme acme2 _Acme_ 中Acme文",
            )
            self.assertEqual(lex.apply("实施实施"), "实施实施")
            self.assertEqual(lex.apply(""), "")


    def test_short_cache_bounded_and_long_sentences_not_retained(self):
        lex = rules("鲸尾", "海岸线", "Luna|lu na")
        for i in range(540):
            lex.apply("云" + chr(0x4e00 + i), True)
        self.assertEqual(lex._short_pinyin.cache_info().currsize, 512)
        initial = lex._short_pinyin.cache_info()
        self.assertEqual(lex.apply("露娜" * 100), "Luna" * 100)
        self.assertEqual(lex._short_pinyin.cache_info(), initial)

    def test_postprocess_flags_and_spaces(self):
        from app.postprocess import normalize
        lex = rules("鲸围=>鲸尾", "事实", "GPUI", "Luna|lu na")
        text = "鲸 围，露 娜实施 gpui"
        self.assertEqual(normalize(text, {"apply_dict": False}, lex), "鲸围，露娜实施 gpui")
        self.assertEqual(normalize(text, {}, lex), "鲸尾，Luna实施 GPUI")
        self.assertEqual(normalize(text, {"homophones": True}, lex), "鲸尾，Luna事实 GPUI")
