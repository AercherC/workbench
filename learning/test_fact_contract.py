"""可信审核的事实值/关系合同；复用真实缓存候选，不调用抽取模型。"""
import json
from pathlib import Path
import pytest
from learning.project_memory import MemoryDB
from learning.memory_extraction import Review, Evidence, validate


def replay(db, project, candidates):
    """从原始来源正常生成待审提议，保留缓存模型输出身份。"""
    ids=[]
    for i,c in enumerate(candidates):
        session=f"source-{i}"
        db.bind(session,project)
        source=f"{session}/0"
        payload={**c['payload'], 'source':source}
        e=c['evidence']
        status,reason=validate(payload,Evidence(source,'user',e['raw'],e['observed']))
        db.record(session,0,'user',e['raw'],e['observed'],[],proposals=[{'payload':payload,'status':status,'reason':reason}])
        ids.append(db.db.execute('select id from proposals where source=?',(source,)).fetchone()[0])
    return ids


def cached():
    return json.loads((Path(__file__).parent/'fixtures/fact_contract.json').read_text(encoding='utf-8'))['candidates']


def test_same_value_and_report_history(tmp_path):
    db=MemoryDB(tmp_path/'m.sqlite');p=db.register(tmp_path/'work');db.bind('query',p)
    ids=replay(db,p,cached());review=Review(db)
    review.decide(ids[0],approve=True,fact_key='mcu',canonical_value='MCU marathon: about 2 weeks',semantic_confirmed=True)
    first=db.db.execute('select id from memories').fetchone()[0]
    review.decide(ids[1],approve=True,fact_key='mcu',canonical_value='MCU marathon: about 2 weeks',semantic_confirmed=True,
        relation={'kind':'same_value','target_id':first},basis='同一MCU观看事件，第二来源重复约两周')
    movies=db.retrieve('query','weeks',budget=10000)
    assert len(movies)==2 and {m['status'] for m in movies}=={'active'}
    assert len({m['source'] for m in movies})==2
    review.decide(ids[2],approve=True,fact_key='pb',canonical_value='achieved charity 5K PB: 27:12',semantic_confirmed=True)
    old=db.db.execute("select id from memories where fact_key='pb'").fetchone()[0]
    review.decide(ids[3],approve=True,fact_key='pb',canonical_value='achieved charity 5K PB: 25:50',semantic_confirmed=True,
        relation={'kind':'later_report','target_id':old},basis='较晚来源明确陈述已有PB，非期望目标')
    pb=db.retrieve('query','personal best',budget=10000)
    assert {m['report_role'] for m in pb}=={'latest_report','previous_report'}
    assert next(m for m in pb if m['report_role']=='latest_report')['canonical_value'].endswith('25:50')
    assert {m['status'] for m in pb}=={'active'} and all(m['revision']==0 for m in pb)
    past=db.retrieve('query','personal best',at='2023-05-26T00:00:00+00:00',budget=10000)
    assert len(past)==1 and '27:12' in past[0]['text']
    db.close()


def test_report_word_forms_use_only_slots_left_by_literal_matches(tmp_path):
    """普通报告的词形补充不能挤掉唯一字面命中的可信旧报告。"""
    db = MemoryDB(tmp_path / "memory.sqlite")
    project = db.register(tmp_path / "project")
    db.bind("query", project)
    candidates = []
    for raw, observed in (
        ("I spent 75 dollars on transit.", "2026-01-01T00:00:00Z"),
        ("My updated monthly bus fare is 90 dollars.", "2026-02-01T00:00:00Z"),
    ):
        candidates.append({
            "evidence": {"raw": raw, "observed": observed},
            "payload": {"kind": "fact", "text": raw, "quote": raw, "key_proposal": "fare",
                        "effective": None, "revision": False, "shared": False},
        })
    first, second = replay(db, project, candidates)
    review = Review(db)
    review.decide(first, approve=True, fact_key="fare", canonical_value="75", semantic_confirmed=True)
    old = db.retrieve("query", "spent transit")[0]
    review.decide(second, approve=True, fact_key="fare", canonical_value="90", semantic_confirmed=True,
                  relation={"kind": "later_report", "target_id": old["id"]}, basis="同一公交支出的更新")
    db.bind("ordinary", project)
    raw = "I spend 30 dollars on books."
    payload = candidates[0]["payload"] | {"source": "ordinary/0", "text": raw, "quote": raw}
    status, reason = validate(payload, Evidence("ordinary/0", "user", raw, "2026-02-01T00:00:00Z"))
    db.record("ordinary", 0, "user", raw, "2026-02-01T00:00:00Z", [], publish_reports=True,
              proposals=[{"payload": payload, "status": status, "reason": reason}])

    rows = db.retrieve("query", "spent transit", limit=1, references=True)
    assert [(row["source"], row["report_role"]) for row in rows] == [(old["source"], "previous_report")]
    rows = db.retrieve("query", "spent transit", limit=2, references=True)
    assert [row["source"] for row in rows] == [old["source"], "ordinary/0"]
    db.close()


def test_semantic_permissions_and_unresolved_values(tmp_path):
    """目标或模型提议不能从低权限路径获得更新关系；可信审核承担自然语言语义。"""
    db=MemoryDB(tmp_path/'m.sqlite');p=db.register(tmp_path/'work');db.bind('query',p)
    ids=replay(db,p,cached()[2:]);review=Review(db)
    with pytest.raises(ValueError,match='semantic confirmation'):
        review.decide(ids[0],approve=True,fact_key='pb',canonical_value='27:12')
    assert not db.retrieve('query','personal best')
    review.decide(ids[0],approve=True,fact_key='pb',canonical_value='27:12',semantic_confirmed=True)
    target=db.db.execute('select id from memories').fetchone()[0]
    with pytest.raises(ValueError,match='same project/fact_key'):
        review.decide(ids[1],approve=True,fact_key='other',canonical_value='25:50',semantic_confirmed=True,
            relation={'kind':'later_report','target_id':target},basis='unsupported cross-key relation')
    other=db.register(tmp_path/'other')
    # 新项目使用不同来源Session，避免覆盖原绑定。
    db.bind('foreign',other);c=cached()[3];payload={**c['payload'],'source':'foreign/0'}
    db.record('foreign',0,'user',c['evidence']['raw'],c['evidence']['observed'],[],proposals=[{'payload':payload,'status':'pending','reason':'review'}])
    foreign=review.list()[-1]['id']
    with pytest.raises(ValueError,match='same project/fact_key'):
        review.decide(foreign,approve=True,fact_key='pb',canonical_value='25:50',semantic_confirmed=True,
            relation={'kind':'later_report','target_id':target},basis='unsupported cross-project relation')
    review.decide(ids[1],approve=True,fact_key='pb',canonical_value='25:50',semantic_confirmed=True,
        relation={'kind':'unresolved','target_id':target},basis='审核未确认新旧事件关系')
    assert {r['status'] for r in db.retrieve('query','personal best',budget=10000)}=={'conflict'}
    # 已批准候选不可重审；后续关系不绕过原合同。
    with pytest.raises(ValueError,match='not pending'):
        review.decide(ids[1],approve=True,fact_key='pb',semantic_confirmed=True)
    goal='I want to run a 5K in 25:50 next month.'
    db.bind('goal',p);payload={**c['payload'],'source':'goal/0','text':goal,'quote':goal}
    db.record('goal',0,'user',goal,'2023-06-01T00:00:00+00:00',[],proposals=[{'payload':payload,'status':'pending','reason':'review'}])
    goal_id=review.list()[-1]['id']
    with pytest.raises(ValueError,match='semantic confirmation'):
        review.decide(goal_id,approve=True,fact_key='pb',canonical_value='25:50',relation={'kind':'later_report','target_id':target},basis='model suggestion only')
    assert not any(r['source']=='goal/0' for r in db.retrieve('query','5K',budget=10000))
    # 后到消息回顾更早事件，即使通过语义确认也不满足后续事实时间约束。
    db.bind('retrospective',p)
    earlier={**c['payload'],'source':'retrospective/0','effective':'2023-05-24T00:00:00+00:00'}
    db.record('retrospective',0,'user',c['evidence']['raw'],'2023-06-01T00:00:00+00:00',[],proposals=[{'payload':earlier,'status':'pending','reason':'explicit historical-time review'}])
    retrospective=review.list()[-1]['id']
    with pytest.raises(ValueError,match='later source and fact time'):
        review.decide(retrospective,approve=True,fact_key='pb',canonical_value='25:50',semantic_confirmed=True,
            relation={'kind':'later_report','target_id':target},basis='回顾早期事件，不能自动替代')
    db.close()


def test_public_review_metadata_and_legacy_reopen(tmp_path):
    """真实审核文件传递语义元数据并导出已有ID；旧库空字段仍保持保守规则。"""
    from learning.public_eval import export_review, apply_review
    import sqlite3
    run=tmp_path/'run';run.mkdir()
    db=MemoryDB(run/'memory.sqlite');p=db.register(tmp_path/'project');db.bind('query',p)
    replay(db,p,cached()[:2]);db.close()
    (run/'run.json').write_text(json.dumps({'run_id':'bound','phase':'awaiting_review','reviews':[]}))
    bundle=export_review(run)
    first=bundle['candidates'][0]
    decision={'approve':True,'fact_key':'mcu','canonical_value':'MCU marathon about 2 weeks','semantic_confirmed':True,'basis':'原始用户来源支持MCU时长'}
    apply_review(run,{'run_id':'bound','reviewer':'test','review_kind':'test-script','decisions':[{k:first[k] for k in ('id','source','payload')}|{'decision':decision}]})
    bundle=export_review(run);target=bundle['approved_memories'][0]['id'];second=bundle['candidates'][0]
    decision={**decision,'relation':{'kind':'same_value','target_id':target},'basis':'同一MCU观看事件重复支持'}
    apply_review(run,{'run_id':'bound','reviewer':'test','review_kind':'test-script','decisions':[{k:second[k] for k in ('id','source','payload')}|{'decision':decision}]})
    saved=json.loads((run/'run.json').read_text(encoding='utf-8'))
    assert saved['reviews'][-1]['basis']=='同一MCU观看事件重复支持'
    assert saved['reviews'][-1]['decision']['relation']['target_id']==target
    # 模拟升级前真实schema：移除新列后重开，不回填或猜测旧语义。
    connection=sqlite3.connect(run/'memory.sqlite')
    for column in ('canonical_value','relation_kind','related_memory_id','review_basis'):
        connection.execute(f'ALTER TABLE memories DROP COLUMN {column}')
    connection.commit();connection.close()
    db=MemoryDB(run/'memory.sqlite')
    old=db.retrieve('query','weeks',budget=10000)
    assert len(old)==2 and all(m['canonical_value'] is None for m in old)
    assert {m['status'] for m in old}=={'conflict'}
    assert old[0]['id']==target
    db.close()


def test_reviewed_event_keeps_same_source_qualification(tmp_path):
    """可信审核可补足同源的参与限定，仍按项目和观察时点投影。"""
    quote = "I joined the museum tour on February 24th"
    value = quote + ", and it sparked my interest in ancient art."
    observed = "2023-03-08T07:28:00+00:00"
    db = MemoryDB(tmp_path / "memory.sqlite")
    project = db.register(tmp_path / "project")
    db.bind("query", project)
    db.bind("other", db.register(tmp_path / "other"))
    candidate, = replay(db, project, [{
        "evidence": {"raw": value + " Next month I hope to visit another museum.",
                     "observed": observed},
        "payload": {"kind": "fact", "text": quote, "quote": quote, "key_proposal": "museum_tour",
                    "effective": None, "revision": False, "shared": False},
    }])
    review = Review(db)
    decision = {"approve": True, "fact_key": "museum_tour", "canonical_value": value}
    with pytest.raises(ValueError, match="semantic confirmation"):
        review.decide(candidate, **decision)
    assert db.retrieve("query", "museum tour", at=observed, references=True) == []

    review.decide(candidate, **decision, semantic_confirmed=True)
    row, = db.retrieve("query", "museum tour", at=observed, budget=3500, references=True)
    assert (row["canonical_value"], row["quote"], row["text"]) == (value, quote, quote)
    assert (row["source"], row["observed"], row["report_role"]) == (
        "source-0/0", observed, "latest_report",
    )
    assert "user_message" not in row
    assert db.retrieve("query", "museum tour", at="2023-03-08T07:27:59+00:00", references=True) == []
    assert db.retrieve("other", "museum tour", at=observed, references=True) == []
    db.close()
