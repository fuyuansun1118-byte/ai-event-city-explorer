"""Live event search UI; itinerary and LLM generation are separate future work."""
import os
from pathlib import Path
from datetime import datetime,timedelta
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
st.caption('Event search is available. AI recommendations and itinerary planning are coming next.')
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
    st.download_button('Download these search results (JSON)',data=__import__('json').dumps(data,indent=2),file_name='city_events_'+data['date']+'.json',mime='application/json')
if st.button('Check backend connection'):
    try:
        with httpx.Client(timeout=5,trust_env=False) as client:
            response=client.get(base+'/health');response.raise_for_status()
        st.success('Backend is running.')
        st.json(response.json())
    except (httpx.HTTPError,ValueError):
        st.error('Backend unavailable. Start FastAPI using the README instructions.')
