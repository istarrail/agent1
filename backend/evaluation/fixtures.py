"""Frozen synthetic POIs/transport: controlled planner fixtures, not current real-world prices."""
import pandas as pd


def planning_data(start='北京', target='杭州', scenario='normal'):
    pois = [{'name': f'{target}景点{i}', 'price': 10, 'rating': 4.5, 'lat': 30.0, 'lon': 120.0, 'opentime': '08:00', 'endtime': '21:00', 'recommendmaxtime': 1} for i in range(8)]
    restaurants = [{'name': f'{target}餐厅{i}', 'price': 15, 'rating': 4.5, 'lat': 30.0, 'lon': 120.0, 'opentime': '07:00', 'endtime': '22:00'} for i in range(10)]
    hotels = [{'name': f'{target}酒店', 'price': 80, 'numbed': 2, 'lat': 30.0, 'lon': 120.0}]
    rides = [dict(start_city=start, end_city=target, BeginTime='08:00', EndTime='10:00', Cost=100, TrainID='G101', From=start, To=target, transport_type='train'), dict(start_city=target, end_city=start, BeginTime='20:00', EndTime='22:00', Cost=100, TrainID='G102', From=target, To=start, transport_type='train')]
    if scenario == 'no_hotels':
        hotels = []
    if scenario == 'no_return':
        rides = rides[:1]
    if scenario == 'late_return':
        rides[1].update(BeginTime='09:00', EndTime='11:00')
    if scenario == 'no_restaurants':
        restaurants = []
    return {'attractions': pd.DataFrame(pois), 'restaurants': pd.DataFrame(restaurants), 'accommodations': pd.DataFrame(hotels), 'intercity_transport': pd.DataFrame(rides)}
