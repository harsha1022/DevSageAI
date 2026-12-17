package com.devsage.sample;

import java.util.List;

public class OrderService {
    private final String serviceName;

    public OrderService(String serviceName) {
        this.serviceName = serviceName;
    }

    public int countItems(List<String> items) {
        return items == null ? 0 : items.size();
    }
}
