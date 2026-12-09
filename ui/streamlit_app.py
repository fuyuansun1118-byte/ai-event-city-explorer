"""Live event search and deterministic single-day planning UI."""
import os
import json
from pathlib import Path
from datetime import datetime,timedelta,time
from zoneinfo import ZoneInfo
import httpx
import streamlit as st
from dotenv import dotenv_values

local=dotenv_values(Path(__file__).resolve().parents[1]/'.env')
base=os.getenv('API_BASE_URL') or local.get('API_BASE_URL') or 'http://127.0.0.1:8000'
base=base.rstrip('/')
st.set_page_config(page_title='AI Event City Explorer',page_icon='🗽')
st.title('AI Event City Explorer')
st.write('Discover real events around New York City using PredictHQ.')
st.caption('Search activities or build a rule-based day plan below. AI explanations are not connected yet.')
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

st.divider()
st.header('Build a rule-based day plan')
st.caption('Uses PredictHQ and deterministic rules. No OpenAI call is made. Your LLM teammate can use the downloadable context later.')
previous=st.session_state.get('plan_results',{})
choices=dict(st.session_state.get('plan_event_catalog',{}))
choices.update({e['id']:e['title'] for e in st.session_state.get('event_results',{}).get('events',[])})
choices.update({e['event_id']:e['title'] for e in previous.get('validated_itinerary',{}).get('items',[])})
st.session_state['plan_event_catalog']=choices
with st.form('day_plan'):
    plan_day=st.date_input('Plan date',value=day,key='plan_day')
    plan_categories=st.multiselect('Plan categories',list(labels),default=['Concerts','Performing arts','Sports','Festivals','Community'],key='plan_categories')
    plan_keywords=st.text_input('Preference keywords (comma-separated, optional)',max_chars=400,key='plan_keywords')
    a,b=st.columns(2)
    available_start=a.time_input('Available from',value=time(9,0),key='available_start')
    available_end=b.time_input('Available until',value=time(23,0),key='available_end')
    pace=st.selectbox('Pace',['balanced','relaxed','busy'],key='plan_pace')
    period=st.selectbox('Preferred time (soft preference)',['Any','morning','afternoon','evening'],key='plan_period')
    a,b=st.columns(2)
    max_events=a.number_input('Maximum events',min_value=1,max_value=6,value=3,key='plan_max_events')
    buffer=b.number_input('Minimum transfer buffer (minutes)',min_value=0,max_value=180,value=30,key='plan_buffer')
    st.caption('Relaxed pace adds 30 minutes to the buffer and caps the plan at 2 events. Balanced caps it at 3; busy at 6. These are fixed rules, not route travel estimates.')
    budget=st.number_input('Ticket budget (USD per person)',min_value=0.0,max_value=10000.0,value=100.0,step=10.0,key='plan_budget')
    strict=st.checkbox('Require verified ticket prices within budget',value=False,key='plan_strict')
    st.caption('PredictHQ prices are unavailable here. Strict-budget mode may produce an empty plan. Otherwise costs remain unconfirmed.')
    allow_estimates=st.checkbox('Allow clearly labelled estimated durations when an end time is missing',value=False,key='plan_allow_estimates')
    duration=st.number_input('Estimated duration (minutes)',min_value=30,max_value=480,value=120,key='plan_duration')
    exclusions=st.multiselect('Exclude events and regenerate',list(choices),format_func=lambda x:choices[x],key='plan_exclusions')
    a,b=st.columns(2)
    plan_radius=a.slider('Plan radius from NYC center (km)',min_value=1,max_value=50,value=30,key='plan_radius')
    plan_pages=b.number_input('Maximum provider pages (50 records each)',min_value=1,max_value=5,value=3,key='plan_pages')
    plan_submit=st.form_submit_button('Generate / revise day plan',type='primary')
if plan_submit:
    st.session_state.pop('plan_results',None)
    if not plan_categories:st.warning('Choose at least one plan category.')
    else:
        body={'constraints':{'city':'New York','date':plan_day.isoformat(),'timezone':'America/New_York',
              'available_start':available_start.strftime('%H:%M'),'available_end':available_end.strftime('%H:%M'),
              'ticket_budget_usd':budget,'strict_budget':strict},
              'preferences':{'preferred_categories':[labels[x] for x in plan_categories],
                 'keywords':[x.strip() for x in plan_keywords.split(',') if x.strip()],
                 'preferred_time_period':None if period=='Any' else period,'pace':pace},
              'excluded_event_ids':exclusions,'transfer_buffer_minutes':buffer,
              'allow_estimated_durations':allow_estimates,'estimated_duration_minutes':duration,
              'max_events':max_events,'max_pages':plan_pages,'radius_km':plan_radius,'output_language':'en'}
        try:
            with st.spinner('Retrieving events and checking scheduling rules...'),httpx.Client(timeout=150,trust_env=False) as client:
                response=client.post(base+'/plan',json=body)
            if response.status_code!=200:
                try:detail=response.json().get('detail','Planning failed.')
                except ValueError:detail='Planning failed.'
                st.error(str(detail))
            else:
                st.session_state['plan_results']=response.json()
                st.rerun()
        except (httpx.RequestError,ValueError):st.error('Planning service unavailable. Try again later.')
if 'plan_results' in st.session_state:
    result=st.session_state['plan_results'];plan=result['validated_itinerary']
    st.subheader('Your rule-based itinerary')
    st.caption('Request date: '+result['request']['constraints']['date']+' | Generated: '+result['generated_at'])
    st.write(f"Selected {len(plan['items'])} events from {result['source']['retrieved_count']} retrieved records. Effective transfer buffer: {plan['effective_transfer_buffer_minutes']} minutes.")
    if not plan['items']:st.info('No itinerary fits these rules. Check rejection counts or change your inputs.')
    for index,item in enumerate(plan['items'],1):
        with st.container(border=True):
            st.text(f"{index}. {item['title']}\n{item['planned_start']} to {item['planned_end']}\nVenue: {item['venue'] or 'Unavailable'}")
            if item['end_time_estimated']:st.warning('End time is estimated, not source-confirmed.')
            if item['gap_from_previous_minutes'] is not None:st.caption(f"Gap after previous event: {item['gap_from_previous_minutes']} minutes")
            st.caption('Event ID: '+item['event_id'])
    if plan['total_ticket_cost_usd'] is None:st.warning('Total ticket cost cannot be confirmed. Unknown prices are not free.')
    else:st.write('Verified ticket total (USD):',plan['total_ticket_cost_usd'])
    with st.expander('Why some events were excluded'):
        st.json(result['rejection_counts'])
        st.json(result['unselected_events'])
    with st.expander('Assumptions and limitations'):
        for warning in result['warnings']:st.write(warning)
    st.download_button('Download day plan JSON',data=json.dumps(result,indent=2),file_name='day_plan.json',mime='application/json')
    st.download_button('Download JSON for LLM teammate',data=json.dumps(result['llm_context'],indent=2),file_name='llm_explanation_request.json',mime='application/json')
