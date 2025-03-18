import React from 'react';
import ReactApexChart from 'react-apexcharts';

const ApexChart = () => {
    const [state] = React.useState({
        series: [{
            name: 'Positive Feedback',
            data: [80, 120, 90, 150, 130, 200, 180]
        }, {
            name: 'Negative Feedback',
            data: [20, 40, 30, 60, 50, 70, 65] 
        }],
        options: {
            chart: {
                height: 350,
                type: 'area'
            },
            dataLabels: {
                enabled: false
            },
            stroke: {
                curve: 'smooth'
            },
            xaxis: {
                type: 'category',
                categories: [
                    "Feedback Point 1",
                    "Feedback Point 2",
                    "Feedback Point 3",
                    "Feedback Point 4",
                    "Feedback Point 5",
                    "Feedback Point 6",
                    "Feedback Point 7"
                ]
            },
            tooltip: {
                x: {
                    show: true,
                    formatter: (val) => `Point: ${val}`
                },
                y: {
                    formatter: (val) => `Feedback: ${val}`
                },
            },
            title: {
                text: 'Sentiment Analysis - Positive vs Negative Feedback',
                align: 'center',
                margin: 10,
                style: {
                    fontSize: '20px',
                    fontWeight: 'bold'
                }
            },
            colors: ['#00E396', '#FF4560'] 
        },
    });

    return (
        <div>
            <div id="chart">
                <ReactApexChart options={state.options} series={state.series} type="area" height={350} />
            </div>
        </div>
    );
}

export default ApexChart;
