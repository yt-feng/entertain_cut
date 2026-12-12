"""Source and caption regressions."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from media_posts import parse
from media_feed import eligible, tt
from media_subtitles import captions, verified_source


class SourceTests(unittest.TestCase):
    def test_no_quoted_reposted_or_shared_media(self):
        clip=dict(type="video",source_user_id_str="2",video_info=dict(duration_millis=24000,variants=[
            dict(content_type="video/mp4",url="https://video.twimg.com/test.mp4",bitrate=500)]))
        legacy=dict(user_id_str="2",id_str="102",full_text="test",extended_entities=dict(media=[clip]))
        author=dict(rest_id="2",core=dict(screen_name="test"),legacy=dict(followers_count=123))
        post=dict(legacy=legacy,core=dict(user_results=dict(result=author)))
        content=dict(itemContent=dict(tweet_results=dict(result=post)))
        block=dict(entries=[dict(content=content)])
        body=dict(search_by_raw_query=dict(search_timeline=dict(timeline=dict(instructions=[block]))))
        data=dict(data=dict(data=body))
        self.assertEqual(parse(data)[0]["fans"],123)
        legacy["is_quote_status"]=True
        self.assertFalse(parse(data))
        del legacy["is_quote_status"]
        legacy["retweeted_status_result"]=dict(result=dict(rest_id="117"))
        self.assertFalse(parse(data))
        del legacy["retweeted_status_result"]
        clip["source_user_id_str"]="4"
        self.assertFalse(parse(data))

    def test_unknown_counts_are_not_low(self):
        item=dict(author=dict(unique_id="test"),aweme_id="12345678900",statistics=dict(digg_count=900),
                  video=dict(duration=24000),create_time=1234)
        cfg=dict(max_fans=3000,likes=250,comments=0,ratio=.1)
        for count in (None,"unknown",0,3500,True):
            item["author"]["follower_count"]=count
            self.assertFalse(eligible(next(tt(item)),cfg))
        item["author"]["follower_count"]=205
        self.assertTrue(eligible(next(tt(item)),cfg))

    def test_account_and_post_must_both_match(self):
        row = dict(url="test", handle="alice", country="GB", post_region="GB")
        context = dict(country="GB", username="alice", status="200")
        config = dict(regions=["GB"], verified_accounts={"test": context})
        self.assertTrue(verified_source(config, row))
        self.assertFalse(verified_source({}, row))
        for change in (dict(post_region=""), dict(country="AU"), dict(handle="bob"), dict(url="elsewhere")):
            self.assertFalse(verified_source(config, {**row, **change}))
        self.assertFalse(verified_source({**config, "regions": ["AU"]}, row))

    def test_times_and_overlaps(self):
        lines = [[.2,1.235,"开始了","开始"],[2.4,3.2,"结束了","结束"]]
        cues,text = captions(lines,3.2)
        self.assertIn("00:00:01,235",text)
        self.assertEqual(cues[1]["start"],2.4)
        with self.assertRaises(ValueError):
            captions(lines[::-1],3.2)
        with self.assertRaises(ValueError):
            captions(lines,3)
