"""Live event search and deterministic single-day planning UI."""
import os
import sys
import json
from pathlib import Path
from datetime import datetime,timedelta,time
from zoneinfo import ZoneInfo
import httpx
import streamlit as st
from dotenv import dotenv_values
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ui.demo_flow import (CATEGORY_LABELS, DemoError, backend_call, checked_preferences, checked_explanation,
                          signature, synchronize, clear_plan, preference_updates)

local=dotenv_values(Path(__file__).resolve().parents[1]/'.env')
base=os.getenv('API_BASE_URL') or local.get('API_BASE_URL') or 'http://127.0.0.1:8000'
base=base.rstrip('/')
st.set_page_config(page_title='AI Event City Explorer',page_icon='🗽')
queued=st.session_state.pop('demo_apply_next_run',None)
if queued:
    for key,value in queued['widgets'].items():st.session_state[key]=value
    st.session_state['confirmed_preferences']=queued['response']
st.title('AI Event City Explorer')
st.write('Discover real events around New York City using PredictHQ.')
st.caption('Search and rule-based planning are available. Optional LLM steps require the teammate backend and explicit button clicks.')
labels={'Concerts':'concerts','Performing arts':'performing-arts','Sports':'sports',
        'Festivals':'festivals','Community':'community','Expos':'expos','Conferences':'conferences'}
with st.form('event_search'):
    st.text_input('City',value='New York',disabled=True)
    day=st.date_input('Event start date',value=datetime.now(ZoneInfo('America/New_York')).date()+timedelta(days=1))
    selected=st.multiselect('Categories',list(labels),default=['Concerts','Performing arts','Sports','Festivals','Community'])
    keyword=st.text_input('Keyword (optional)',max_chars=100,placeholder='jazz')
    a,b=st.columns(2)
    radius=a.slider('Radius from city center (km)',min_value=1,max_value=50,value=30)
    limit=b.selectbox('Results per page',[10,20,50],index=1)
    page=st.number_input('Page (0 is the first page)',min_value=0,max_value=19,value=0)
    submitted=st.form_submit_button('Search real events',type='primary')
if submitted:
    st.session_state.pop('event_results',None)
    if not selected:
        st.warning('Choose at least one category.')
    else:
        params={'date':day.isoformat(),'category':','.join(labels[x] for x in selected),
                'radius_km':radius,'limit':limit,'page':page}
        if keyword.strip():params['keyword']=keyword.strip()
        try:
            with st.spinner('Searching PredictHQ...'),httpx.Client(timeout=35,trust_env=False) as client:
                response=client.get(base+'/events',params=params)
            if response.status_code!=200:
                try:detail=response.json().get('detail','Search failed.')
                except ValueError:detail='Search failed.'
                st.error(str(detail))
            else:
                st.session_state['event_results']=response.json()
        except (httpx.RequestError,ValueError):
            st.error('Backend unavailable or returned unreadable data. Start FastAPI and retry.')
if 'event_results' in st.session_state:
    data=st.session_state['event_results']
    st.subheader(f"{data['returned_count']} events on {data['date']}")
    st.caption(f"PredictHQ | America/New_York | Page {data['page']} | Cached: {data['cached']} | Retrieved: {data['fetched_at']}")
    if not data['events']:st.info('No matching events returned. Try another date/category or check subscription coverage.')
    for event in data['events']:
        with st.container(border=True):
            st.text(event['title'])
            st.text(f"Category: {event['category']}\nStart: {event['start_local']}\nEnd: {event['end_local'] or 'Unavailable'}")
            st.text(f"Venue: {event['venue'] or 'Unavailable'}\nAddress: {event['address'] or 'Unavailable'}")
            st.caption('Ticket price unavailable; this does not mean free.')
            if event['time_confidence']!='as_reported_by_provider':
                st.warning('Exact start time may be unknown; do not schedule without confirming it.')
            if event['source_url']:st.link_button('Source listing',event['source_url'])
            else:st.caption('Original listing link unavailable.')
            st.caption('PredictHQ event ID: '+event['source_event_id'])
    if data['has_more']:st.info('More provider results may be available. Increase the page number and search again.')
    with st.expander('Data limitations'):
        for note in data['notes']:st.write(note)
    st.download_button('Download these search results (JSON)',data=json.dumps(data,indent=2),file_name='city_events_'+data['date']+'.json',mime='application/json')
if st.button('Check backend connection'):
    try:
        with httpx.Client(timeout=5,trust_env=False) as client:
            response=client.get(base+'/health');response.raise_for_status()
        st.success('Backend is running.')
        st.json(response.json())
    except (httpx.HTTPError,ValueError):
        st.error('Backend unavailable. Start FastAPI using the README instructions.')



def show_llm_info(info):
    if info.get('source')=='fixture':
        st.warning('TEST MODEL REPLY: fixture mode, not a real model response. Do not use this result in experiments.')
    else:st.caption('Model response received from backend: '+str(info.get('model','Unknown model')))
    with st.expander('Model source and token usage'):
        st.json(info)


st.divider()
st.header('Plan your day')
st.caption('Fill in fixed constraints and preferences. You can use the rule planner directly, or parse natural-language wishes first. Only the two explicitly labelled LLM buttons call the model.')
choices=dict(st.session_state.get('plan_event_catalog',{}))
choices.update({e['id']:e['title'] for e in st.session_state.get('event_results',{}).get('events',[])})
choices.update({e['event_id']:e['title'] for e in st.session_state.get('plan_results',{}).get('validated_itinerary',{}).get('items',[])})
st.session_state['plan_event_catalog']=choices
# Outside a form: edits immediately invalidate derived results, without sending API calls.
plan_day=st.date_input('Plan date',value=day,key='plan_day')
a,b=st.columns(2)
available_start=a.time_input('Available from',value=time(9,0),key='available_start')
available_end=b.time_input('Available until',value=time(23,0),key='available_end')
budget=st.number_input('Ticket budget (USD per person)',min_value=0.0,max_value=10000.0,value=100.0,step=10.0,key='plan_budget')
strict=st.checkbox('Require verified ticket prices within budget',value=False,key='plan_strict')
st.caption('Unknown prices are not free. With current PredictHQ records, strict-budget mode may return an empty plan.')
user_text=st.text_area('Describe your preferences (optional)',max_chars=1000,placeholder='晚上想听爵士，安排轻松一点',key='demo_user_text')
plan_categories=st.multiselect('Plan categories',list(CATEGORY_LABELS),default=['Concerts','Performing arts','Sports','Festivals','Community'],key='plan_categories')
plan_keywords=st.text_input('Preference keywords (comma-separated, optional)',max_chars=400,key='plan_keywords')
a,b=st.columns(2)
pace=a.selectbox('Pace',['balanced','relaxed','busy'],key='plan_pace')
period=b.selectbox('Preferred time (soft preference)',['Any','morning','afternoon','evening'],key='plan_period')
a,b=st.columns(2)
max_events=a.number_input('Maximum events',min_value=1,max_value=6,value=3,key='plan_max_events')
buffer=b.number_input('Minimum transfer buffer (minutes)',min_value=0,max_value=180,value=30,key='plan_buffer')
st.caption('Relaxed pace adds 30 buffer minutes and caps the plan at 2 events; balanced caps it at 3, busy at 6. Buffers are not live travel estimates.')
allow_estimates=st.checkbox('Allow labelled estimated durations for missing end times',value=False,key='plan_allow_estimates')
duration=st.number_input('Estimated duration (minutes)',min_value=30,max_value=480,value=120,key='plan_duration')
exclusions=st.multiselect('Exclude events and regenerate',list(choices),format_func=lambda x:choices[x],key='plan_exclusions')
a,b=st.columns(2)
plan_radius=a.slider('Plan radius from NYC center (km)',min_value=1,max_value=50,value=30,key='plan_radius')
plan_pages=b.number_input('Maximum provider pages (50 records each)',min_value=1,max_value=5,value=3,key='plan_pages')
language=st.selectbox('Explanation language',['en','zh'],key='demo_language')
constraints={'city':'New York','date':plan_day.isoformat(),'timezone':'America/New_York',
    'available_start':available_start.strftime('%H:%M'),'available_end':available_end.strftime('%H:%M'),
    'ticket_budget_usd':budget,'strict_budget':strict}
body={'constraints':constraints,'preferences':{'preferred_categories':[CATEGORY_LABELS[x] for x in plan_categories],
    'keywords':[x.strip() for x in plan_keywords.split(',') if x.strip()],
    'preferred_time_period':None if period=='Any' else period,'pace':pace},
    'excluded_event_ids':exclusions,'transfer_buffer_minutes':buffer,'allow_estimated_durations':allow_estimates,
    'estimated_duration_minutes':duration,'max_events':max_events,'max_pages':plan_pages,
    'radius_km':plan_radius,'output_language':language}
parse_sig=signature({'constraints':constraints,'user_text':user_text})
synchronize(st.session_state,parse_sig,signature(body))

st.subheader('1. Optional preference understanding')
if st.button('Parse preferences with LLM (model usage)',key='demo_parse',disabled=not user_text.strip()):
    clear_plan(st.session_state)
    st.session_state.pop('pending_preferences',None)
    st.session_state.pop('confirmed_preferences',None)
    try:
        with st.spinner('Interpreting preferences...'):
            response=checked_preferences(backend_call(base,'/llm/preferences',{'user_text':user_text,'constraints':constraints}),constraints)
        st.session_state['pending_preferences']=response
    except DemoError as exc:st.error(str(exc))
pending=st.session_state.get('pending_preferences')
if pending:
    show_llm_info(pending['llm'])
    st.write('Review these parsed preferences before applying them:')
    st.json({'preferences':pending['preferences'],'max_events':pending.get('max_events'),
             'defaults_applied':pending.get('defaults_applied',[])})
    questions=pending['clarification_questions']
    for question in questions:
        st.warning(question['question'])
        if question.get('reason'):st.caption(question['reason'])
    if questions:st.info('Update the form or preference text to resolve these questions, then parse again. Unresolved preferences cannot be applied.')
    if st.button('Confirm and apply parsed preferences',key='demo_confirm',disabled=bool(questions)):
        st.session_state['demo_apply_next_run']={'widgets':preference_updates(pending),'response':pending}
        st.session_state.pop('pending_preferences',None)
        st.rerun()
    if st.button('Discard parsed preferences; use manual fields',key='demo_discard'):
        st.session_state.pop('pending_preferences',None)
        st.rerun()
confirmed=st.session_state.get('confirmed_preferences')
if confirmed:
    st.success('Parsed preferences confirmed. You can still edit the soft preference fields above.')
    show_llm_info(confirmed['llm'])
else:st.caption('No parsed preferences applied. The rule planner uses the explicit form fields only.')

st.subheader('2. Generate or revise the rule-based itinerary')
if st.button('Generate / revise day plan (no LLM call)',type='primary',key='demo_plan',disabled=bool(st.session_state.get('pending_preferences'))):
    clear_plan(st.session_state)
    if not plan_categories:st.warning('Choose at least one plan category.')
    else:
        try:
            with st.spinner('Retrieving events and checking scheduling rules...'):
                response=backend_call(base,'/plan',body)
            if not isinstance(response.get('validated_itinerary'),dict) or not isinstance(response.get('llm_context'),dict):
                raise DemoError('Planner returned an unexpected response.')
            st.session_state['plan_results']=response
            st.rerun()
        except DemoError as exc:st.error(str(exc))
if 'plan_results' in st.session_state:
    result=st.session_state['plan_results'];plan=result['validated_itinerary']
    st.subheader('Your rule-based itinerary')
    st.caption('Request date: '+result['request']['constraints']['date']+' | Generated: '+result['generated_at'])
    st.write(f"Selected {len(plan['items'])} events from {result['source']['retrieved_count']} retrieved records. Effective buffer: {plan['effective_transfer_buffer_minutes']} minutes.")
    if not plan['items']:st.info('No itinerary fits these rules. Check rejection counts or change your inputs. No explanation will be requested for an empty plan.')
    for index,item in enumerate(plan['items'],1):
        with st.container(border=True):
            st.text(f"{index}. {item['title']}\n{item['planned_start']} to {item['planned_end']}\nVenue: {item['venue'] or 'Unavailable'}")
            if item['end_time_estimated']:st.warning('End time is estimated, not source-confirmed.')
            if item['gap_from_previous_minutes'] is not None:st.caption(f"Gap after previous event: {item['gap_from_previous_minutes']} minutes")
            st.caption('Event ID: '+item['event_id'])
    if plan['total_ticket_cost_usd'] is None:st.warning('Total ticket cost cannot be confirmed. Unknown prices are not free.')
    else:st.write('Verified ticket total (USD):',plan['total_ticket_cost_usd'])
    with st.expander('Why some events were excluded'):
        st.json(result['rejection_counts']);st.json(result['unselected_events'])
    with st.expander('Assumptions and limitations'):
        for warning in result['warnings']:st.write(warning)
    st.download_button('Download day plan JSON',data=json.dumps(result,indent=2),file_name='day_plan.json',mime='application/json')
    st.download_button('Download JSON for LLM teammate',data=json.dumps(result['llm_context'],indent=2),file_name='llm_explanation_request.json',mime='application/json')

    st.subheader('3. Optional explanation')
    if st.button('Generate explanation with LLM (model usage)',key='demo_explain',disabled=not bool(plan['event_ids'])):
        st.session_state.pop('explanation_results',None)
        context=dict(result['llm_context'])
        if confirmed:context['user_text']=user_text
        try:
            with st.spinner('Explaining the validated itinerary...'):
                explanation=checked_explanation(backend_call(base,'/llm/explanations',context),context)
            st.session_state['explanation_results']=explanation
            st.session_state['explanation_for_plan']=signature(body)
        except DemoError as exc:st.error(str(exc))
    explanation=st.session_state.get('explanation_results')
    if explanation and st.session_state.get('explanation_for_plan')==signature(body):
        show_llm_info(explanation['llm'])
        st.text(explanation['summary'])
        names={item['event_id']:item['title'] for item in plan['items']}
        for row in explanation['event_explanations']:
            st.text(names[row['event_id']]+': '+row['reason'])
        for tradeoff in explanation['tradeoffs']:st.text('Tradeoff: '+tradeoff)
        for warning in explanation['warnings']:st.warning(warning)
        st.caption('The itinerary and its factual fields above remain the source of truth. The text does not change them.')
        st.download_button('Download explanation JSON',data=json.dumps(explanation,indent=2),file_name='explanation.json',mime='application/json')
