"""Passive admission, deterministic contact and bounded shadow-only affect."""

import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from tests.test_live_facets import event, live
from kryten_llm.components.ambient_relationships import passive_proposals, passive_request
from kryten_llm.models.phase3 import LLMResponse


def worker():
    result, client, ledger = live()
    result.options.ambient_relationships.enabled = True
    result.options.ambient_relationships.shadow_enabled = True
    return result, client, ledger


def lease(proof):
    return SimpleNamespace(source_message_id=proof.source_message_id,user_id=proof.user_id,
                           bot_id=proof.bot_id,room_id=proof.room_id,previous={},
                           resolved={'facets':[],'activeFacetKeys':[]})


async def test_ordinary_chat_exposure_runs_off_reply_path_without_llm():
    w, _, _ = worker()
    incoming = event(message='Thanks, that helped me find the film.')
    assert await w.observe(incoming,'trace') is None
    w.offer_ambient(incoming,'trace')
    assert w.ambient_queue.qsize() == 1
    running = asyncio.create_task(w._ambient_loop())
    try:
        await asyncio.wait_for(w.ambient_queue.join(),1)
    finally:
        running.cancel()
        await asyncio.gather(running,return_exceptions=True)
    assert w.ambient_counters['admitted'] == 1
    item = next(iter(w.inputs.values()))
    proof = SimpleNamespace(source_message_id=item.source.source_id,user_id=item.source.user_id,
                            bot_id=w.route.bot_id,room_id=w.route.room_id)
    w.model.generate_response = AsyncMock(side_effect=AssertionError('No semantic call for familiarity'))
    score = await w._score(lease(proof))
    assert score.relationship_only and score.facets == {} and score.axes == {}
    assert score.exposure.window_seconds == 300
    w.model.generate_response.assert_not_awaited()


async def test_passive_window_preserves_semantic_context_and_direct_path():
    w, _, _ = worker()
    first = event(message='It was a good screening.')
    proof = await w._admit(first,'trace',ambient=True)
    assert proof is not None
    second = first.model_copy(update={'message':'Thanks for the recommendation.',
                                     'timestamp':first.timestamp+timedelta(seconds=1)})
    assert await w._admit(second,'trace',ambient=True) is None
    assert len(w.inputs) == 1 and len(w.ambient_pending) == 2
    w.offer_ambient(event(),'trace')
    assert w.ambient_queue.empty()  # Direct messages stay on their existing admission path.
    direct = await w.observe(event(),'direct')
    assert direct is not None
    w.model.generate_response = AsyncMock(return_value=None)
    score = await w._score(lease(direct))
    assert score.exposure is not None and score.relationship_only
    assert score.facets == {} and score.axes == {}


async def test_passive_excludes_bots_guests_replay_and_overflow():
    w, client, ledger = worker()
    for incoming in [event(username='Other'),event(username='PilotBot'),event(shadow=True),
                     event(timestamp=w.started-timedelta(seconds=1)),event(message='!command')]:
        w.offer_ambient(incoming,'trace')
    assert w.ambient_queue.empty()
    assert await w._admit(event(rank=0,message='Hello room.'),'trace',ambient=True) is not None
    client.get_user.return_value = None
    assert await w._admit(event(rank=0,message='Another message.'),'trace',ambient=True) is None
    ledger.fetchval.return_value = True
    assert await w._admit(event(message='A fresh greeting.'),'trace',ambient=True) is None
    w.ambient_queue = asyncio.Queue(1)
    w.offer_ambient(event(message='Hello room.'),'trace')
    w.offer_ambient(event(message='Another greeting.'),'trace')
    assert w.ambient_counters['overflow'] == 1


async def test_registered_ambient_users_do_not_need_to_address_bot():
    w, _, _ = worker()
    w.options.all_registered_speakers = True
    incoming = event(username='NewRegular',message='Welcome to the screening!')
    assert w.eligible(incoming,incoming.timestamp,ambient=True)
    assert not w.eligible(incoming,incoming.timestamp)
    assert await w._admit(incoming,'trace',ambient=True) is not None


async def test_shadow_persists_cited_proposal_without_message_text_or_application():
    w, _, _ = worker()
    proof = await w._admit(event(message='Welcome! Happy to help you find the schedule.'),'trace',ambient=True)
    proposal = {'user_id':'PilotTester','axis':'warmth','behavior':'helpful','target':'person',
                'confidence':'high','reason':'Helped another viewer find the schedule.',
                'source_ids':[proof.source_message_id]}
    w.model.generate_response = AsyncMock(return_value=LLMResponse(
        content=json.dumps({'proposals':[proposal]}),provider_used='test',model_used='fixture'))
    with patch('kryten_llm.components.live_facets.save_shadow',AsyncMock(return_value=True)) as save:
        await w._score_shadow()
    saved = save.call_args.kwargs
    assert saved['proposals'][0]['change'] == .01
    assert saved['sources'][0]['source_id'] == proof.source_message_id
    assert 'text' not in saved['sources'][0]
    assert w.ambient_counters['shadow_batches'] == 1
    assert w.ambient_pending == {}
    w.model.generate_response.reset_mock()
    await w._score_shadow()
    w.model.generate_response.assert_not_awaited()


async def test_erasure_during_shadow_scoring_prevents_write():
    w, _, ledger = worker()
    proof = await w._admit(event(message='Welcome to the room.'),'trace',ambient=True)
    async def response(_):
        ledger.fetchval.return_value = True
        return LLMResponse(content='{"proposals":[]}',provider_used='test',model_used='fixture')
    w.model.generate_response = AsyncMock(side_effect=response)
    with patch('kryten_llm.components.live_facets.save_shadow',AsyncMock()) as save:
        await w._score_shadow()
    save.assert_not_awaited()
    assert w.ambient_counters['shadow_erased'] == 1


async def test_erasure_during_direct_observer_failure_does_not_credit_contact():
    w, _, ledger = worker()
    proof = await w.observe(event(),'trace')
    async def response(_):
        ledger.fetchval.return_value = True
        return None
    w.model.generate_response = AsyncMock(side_effect=response)
    with pytest.raises(ValueError,match='erasure'):
        await w._score(lease(proof))


async def test_shadow_context_expires_even_without_new_messages():
    w, _, _ = worker()
    await w._admit(event(message='A brief greeting.'),'trace',ambient=True)
    item = next(iter(w.ambient_pending.values()))
    from dataclasses import replace
    w.ambient_pending.clear()
    w.ambient_context[item.source.source_id] = replace(item,timestamp=item.timestamp-timedelta(minutes=10))
    w.model.generate_response = AsyncMock()
    await w._score_shadow()
    assert not w.ambient_context
    w.model.generate_response.assert_not_awaited()


def message(**updates):
    return {'source_id':'help','user_id':'Ada','text':'Happy to help with the schedule.',
            'direct':False,'context_only':False,**updates}


@pytest.mark.parametrize('updates', [{'source_ids':['unknown']},{'user_id':'Bo'},
                                    {'axis':'familiarity'}])
def test_shadow_rejects_unsupported_inferences(updates):
    proposal = {'user_id':'Ada','axis':'warmth','behavior':'helpful','target':'person','confidence':'high',
                'reason':'Helped another viewer.', 'source_ids':['help'],**updates}
    with pytest.raises(ValueError):
        passive_proposals(json.dumps({'proposals':[proposal]}),[message()])


@pytest.mark.parametrize('flag', ['direct','context_only'])
def test_shadow_context_is_not_counted_as_new_evidence(flag):
    proposal = {'user_id':'Ada','axis':'warmth','behavior':'helpful','target':'person','confidence':'high',
                'reason':'Helped another viewer.', 'source_ids':['help']}
    with pytest.raises(ValueError):
        passive_proposals(json.dumps({'proposals':[proposal]}),[message(**{flag:True})])


def test_shadow_prompt_explicitly_handles_quotes_victims_and_hearsay():
    request = passive_request('PilotBot',[message()])
    for cue in ('Movie dialogue','hearsay','target of hostility','uncertain','context_only'):
        assert cue in request.system_prompt
    assert passive_proposals('{"proposals":[]}',[message()]) == []


@pytest.mark.parametrize('updates', [{'behavior':'quoted_or_fiction'},{'behavior':'ambiguous'},
                                    {'behavior':'hearsay'},{'behavior':'neutral'},
                                    {'target':'fiction'},{'target':'unclear'},{'confidence':'low'}])
def test_non_interpersonal_and_uncertain_behavior_is_filtered(updates):
    proposal = {'user_id':'Ada','axis':'warmth','behavior':'helpful','target':'person','confidence':'high',
                'reason':'A classified message.', 'source_ids':['help'],**updates}
    assert passive_proposals(json.dumps({'proposals':[proposal]}),[message()]) == []


@pytest.mark.parametrize('behavior,sign', [('helpful',1),('welcoming',1),('supportive',1),
                                        ('hostile',-1),('exclusionary',-1)])
def test_behavior_determines_direction(behavior,sign):
    proposal = {'user_id':'Ada','axis':'warmth','behavior':behavior,'target':'person','confidence':'high',
                'reason':'A classified message.', 'source_ids':['help']}
    assert passive_proposals(json.dumps({'proposals':[proposal]}),[message()])[0]['change'] == .01*sign
