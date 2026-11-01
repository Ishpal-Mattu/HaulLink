# Install packages:
#   FastAPI: pip3 install fastapi
#   Jinja2Templates: 
#
# Run server: uvicorn main:app --reload


from fastapi import FastAPI, Request
from fastapi.templating import Jinja2Templates

app = FastAPI()
templates = Jinja2Templates(directory="templates")

@app.get("/")
async def root(request: Request):
    return templates.TemplateResponse(request, "index.html", { "title": "Haul Link",
                                                              "message": "Welcome to the Haul Link API!"})

@app.get("/home/shipper")
async def root(request: Request):
    return templates.TemplateResponse(request, "index.html", {"title": "Haul Link",
                                                              "message": "Welcome to the Haul Link API!",
                                                              "isShipper": True})


@app.get("/loads")
async def get_loads(request: Request):
    return templates.TemplateResponse(request, "loads.html", { "title": "Haul Link - Loads",
                                                               "message": "Here are the available load"})


@app.post("/loads")
async def create_load(request: Request):

    # Get load data from form submission
    form_data = await request.form()
    load_name = form_data.get("load_name")
    load_weight = form_data.get("load_weight") 
    load_description = form_data.get("load_description")
    load_pickup_location = form_data.get("load_pickup_location")
    load_delivery_location = form_data.get("load_delivery_location")
    load_earliest_pickup = form_data.get("load_earliest_pickup")
    load_latest_pickup = form_data.get("load_latest_pickup")

    # Save load data to database
    #
    # TO DO   


    return templates.TemplateResponse(request, 
                                      "load_created.html", 
                                      { "title": "Haul Link - Load Created",
                                        "message": f"Load '{load_name}' with weight '{load_weight}' has been created."
                                        })


@app.get("/loads/{load_id}")
async def get_load(request: Request, load_id: int):
    # Fetch load data from database using load_id
    #
    # TO DO

    return templates.TemplateResponse(request, 
                                      "load_details.html", 
                                      { "title": f"Haul Link - Load {load_id}",
                                        "message": f"Details for load with ID {load_id}."
                                        })

@app.post("/loads/{load_id}/claims")
async def claim_load(request: Request, load_id: int):
    # Get claim data from form submission
    form_data = await request.form()
    driver_name = form_data.get("driver_name")
    driver_contact = form_data.get("driver_contact")

    # Save claim data to database
    #
    # TO DO

    return templates.TemplateResponse(request, 
                                      "load_claimed.html", 
                                      { "title": f"Haul Link - Load {load_id} Claimed",
                                        "message": f"Load with ID {load_id} has been claimed by {driver_name}."
                                        })

@app.get("/myclaims")
async def get_my_claims(request: Request):
    # Fetch claimed loads for the current user from the database
    #
    # TO DO

    return templates.TemplateResponse(request, 
                                      "my_claims.html", 
                                      { "title": "Haul Link - My Claims",
                                        "message": "Here are the loads you have claimed."
                                        })

@app.post("/loads/{load_id}/deliver")
async def deliver_load(request: Request, load_id: int):
    # Mark the load as delivered in the database
    #
    # TO DO

    return templates.TemplateResponse(request, 
                                      "load_delivered.html", 
                                      { "title": f"Haul Link - Load {load_id} Delivered",
                                        "message": f"Load with ID {load_id} has been marked as delivered."
                                        })

@app.post("/loads/{load_id}/pickup")
async def pickup_load(request: Request, load_id: int):
    # Mark the load as picked up in the database
    #
    # TO DO

    return templates.TemplateResponse(request, 
                                      "load_picked_up.html", 
                                      { "title": f"Haul Link - Load {load_id} Picked Up",
                                        "message": f"Load with ID {load_id} has been marked as picked up."
                                        })